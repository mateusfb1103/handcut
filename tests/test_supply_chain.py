import hashlib
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import download_vendor  # noqa: E402


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "archive.zip"
        with zipfile.ZipFile(zpath, "w") as zf:
            for arcname, content in entries.items():
                zf.writestr(arcname, content)
        return zpath.read_bytes()


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DownloadVendorIntegrityTests(unittest.TestCase):
    def test_verify_sha256_accepts_valid_hash_and_rejects_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "sample.bin"
            payload = b"handcut-binary-payload"
            target.write_bytes(payload)
            digest = _sha256_hex(payload)

            verified = download_vendor._verify_sha256(target, digest.upper(), "amostra")
            self.assertEqual(verified, digest)

            wrong_digest = "0" * 64
            with self.assertRaises(RuntimeError):
                download_vendor._verify_sha256(target, wrong_digest, "amostra")

    def test_parse_sha256sums_extracts_ytdlp_and_rejects_missing(self):
        digest_a = "a" * 64
        digest_b = "b" * 64
        content = (
            f"{digest_a}  yt-dlp.tar.gz\n"
            f"{digest_b} *yt-dlp.exe\n"
        )
        self.assertEqual(download_vendor._parse_sha256sums(content, "yt-dlp.exe"), digest_b)
        with self.assertRaises(RuntimeError):
            download_vendor._parse_sha256sums(content, "nao-existe.exe")

    def test_ensure_vendor_verifies_hashes_and_extracts_binaries(self):
        ffmpeg_zip = _make_zip_bytes({
            "ffmpeg-9.1-essentials_build/bin/ffmpeg.exe": b"FFMPEG-EXE",
            "ffmpeg-9.1-essentials_build/bin/ffprobe.exe": b"FFPROBE-EXE",
        })
        deno_zip = _make_zip_bytes({"deno.exe": b"DENO-EXE"})
        ytdlp_bytes = b"YTDLP-EXE"

        def fake_download(url: str, destination: Path) -> None:
            if "ffmpeg" in url:
                destination.write_bytes(ffmpeg_zip)
            elif "deno" in url:
                destination.write_bytes(deno_zip)
            elif "yt-dlp" in url:
                destination.write_bytes(ytdlp_bytes)
            else:
                raise AssertionError(f"URL inesperada: {url}")

        with tempfile.TemporaryDirectory() as tmp:
            vendor_dir = Path(tmp) / "vendor"
            with patch.object(download_vendor, "VENDOR_DIR", vendor_dir), \
                 patch.object(download_vendor, "FFMPEG_ZIP_SHA256", _sha256_hex(ffmpeg_zip)), \
                 patch.object(download_vendor, "DENO_ZIP_SHA256", _sha256_hex(deno_zip)), \
                 patch.object(download_vendor, "YTDLP_EXE_SHA256", _sha256_hex(ytdlp_bytes)), \
                 patch.object(download_vendor, "_download_file", side_effect=fake_download):
                download_vendor.ensure_vendor(force=True)

            self.assertEqual((vendor_dir / "ffmpeg.exe").read_bytes(), b"FFMPEG-EXE")
            self.assertEqual((vendor_dir / "ffprobe.exe").read_bytes(), b"FFPROBE-EXE")
            self.assertEqual((vendor_dir / "deno.exe").read_bytes(), b"DENO-EXE")
            self.assertEqual((vendor_dir / "yt-dlp.exe").read_bytes(), ytdlp_bytes)

    def test_ensure_vendor_aborts_on_tampered_download_without_polluting_vendor(self):
        tampered_ffmpeg_zip = _make_zip_bytes({
            "bin/ffmpeg.exe": b"EVIL-FFMPEG",
            "bin/ffprobe.exe": b"EVIL-FFPROBE",
        })

        def fake_download(_url: str, destination: Path) -> None:
            destination.write_bytes(tampered_ffmpeg_zip)

        with tempfile.TemporaryDirectory() as tmp:
            vendor_dir = Path(tmp) / "vendor"
            with patch.object(download_vendor, "VENDOR_DIR", vendor_dir), \
                 patch.object(download_vendor, "FFMPEG_ZIP_SHA256", "f" * 64), \
                 patch.object(download_vendor, "_download_file", side_effect=fake_download):
                with self.assertRaises(RuntimeError):
                    download_vendor.ensure_vendor(force=True)

            self.assertEqual(list(vendor_dir.iterdir()), [])

    def test_ensure_vendor_update_ytdlp_verifies_dynamic_sha256sums(self):
        valid_bytes = b"NEW-YTDLP-BIN"
        valid_sha = _sha256_hex(valid_bytes)
        sums_body = f"{valid_sha}  yt-dlp.exe\n"

        with tempfile.TemporaryDirectory() as tmp:
            vendor_dir = Path(tmp) / "vendor"
            vendor_dir.mkdir(parents=True)
            for name in ("ffmpeg.exe", "ffprobe.exe", "deno.exe"):
                (vendor_dir / name).write_bytes(b"OK")
            (vendor_dir / "yt-dlp.exe").write_bytes(b"OLD-YTDLP")

            # Caso 1: checksum bate -> substitui yt-dlp.exe
            with patch.object(download_vendor, "VENDOR_DIR", vendor_dir), \
                 patch.object(download_vendor, "_resolve_latest_ytdlp_tag", return_value="2026.12.01"), \
                 patch.object(download_vendor, "_download_text", return_value=sums_body), \
                 patch.object(
                     download_vendor,
                     "_download_file",
                     side_effect=lambda _u, dst: dst.write_bytes(valid_bytes),
                 ):
                download_vendor.ensure_vendor(update_ytdlp=True)
            self.assertEqual((vendor_dir / "yt-dlp.exe").read_bytes(), valid_bytes)

            # Caso 2: checksum diverge -> falha e preserva binário anterior
            with patch.object(download_vendor, "VENDOR_DIR", vendor_dir), \
                 patch.object(download_vendor, "_resolve_latest_ytdlp_tag", return_value="2026.12.02"), \
                 patch.object(download_vendor, "_download_text", return_value=sums_body), \
                 patch.object(
                     download_vendor,
                     "_download_file",
                     side_effect=lambda _u, dst: dst.write_bytes(b"CORRUPT-BIN"),
                 ):
                with self.assertRaises(RuntimeError):
                    download_vendor.ensure_vendor(update_ytdlp=True)
            self.assertEqual((vendor_dir / "yt-dlp.exe").read_bytes(), valid_bytes)


class SupplyChainPolicyTests(unittest.TestCase):
    def test_vendor_constants_use_pinned_versions_and_valid_sha256(self):
        for digest in (
            download_vendor.FFMPEG_ZIP_SHA256,
            download_vendor.DENO_ZIP_SHA256,
            download_vendor.YTDLP_EXE_SHA256,
        ):
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

        for url in (
            download_vendor.FFMPEG_ZIP_URL,
            download_vendor.DENO_ZIP_URL,
            download_vendor.YTDLP_EXE_URL,
        ):
            self.assertIn("/releases/download/", url)
            self.assertNotIn("/releases/latest/", url)

    def test_requirements_files_pin_exact_versions(self):
        for req_name in ("requirements.txt", "requirements-dev.txt"):
            lines = (ROOT / req_name).read_text(encoding="utf-8").splitlines()
            for raw_line in lines:
                line = raw_line.strip()
                if not line or line.startswith("#") or line.startswith("-r "):
                    continue
                self.assertIn("==", line, msg=f"Dependência sem versão fixa em {req_name}: {line}")
                self.assertNotIn(">=", line, msg=f"Faixa aberta em {req_name}: {line}")

    def test_dependabot_monitors_github_actions_and_pip(self):
        cfg = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
        self.assertIn('package-ecosystem: "github-actions"', cfg)
        self.assertIn('package-ecosystem: "pip"', cfg)

    def test_workflows_pin_all_actions_by_full_commit_sha(self):
        workflow_files = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
        self.assertTrue(workflow_files)
        uses_pattern = re.compile(r"uses:\s*([^\s#]+)")
        sha_pattern = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+@[0-9a-f]{40}$")
        for wf in workflow_files:
            content = wf.read_text(encoding="utf-8")
            matches = uses_pattern.findall(content)
            self.assertTrue(matches, msg=f"Nenhuma action encontrada em {wf.name}")
            for ref in matches:
                self.assertRegex(
                    ref,
                    sha_pattern,
                    msg=f"Action sem SHA completo de 40 caracteres em {wf.name}: {ref}",
                )


if __name__ == "__main__":
    unittest.main()
