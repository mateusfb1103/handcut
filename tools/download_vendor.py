"""Baixa os binários Windows exigidos em vendor/ para empacotar o Handcut com verificação SHA-256.

Uso:
    python tools/download_vendor.py
    python tools/download_vendor.py --update-ytdlp
    python tools/download_vendor.py --force
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR_DIR = ROOT / "vendor"
USER_AGENT = "Handcut-Build/1.0"

FFMPEG_VERSION = "9.1"
FFMPEG_ZIP_URL = (
    f"https://github.com/GyanD/codexffmpeg/releases/download/{FFMPEG_VERSION}/"
    f"ffmpeg-{FFMPEG_VERSION}-essentials_build.zip"
)
FFMPEG_ZIP_SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"

DENO_VERSION = "v2.9.8"
DENO_ZIP_URL = (
    f"https://github.com/denoland/deno/releases/download/{DENO_VERSION}/"
    "deno-x86_64-pc-windows-msvc.zip"
)
DENO_ZIP_SHA256 = "cba84b26e0df5ae7f74fc66b86a95b866872a86292ebd84fa1e959927edd93bf"

YTDLP_VERSION = "2026.11.23"
YTDLP_EXE_URL = (
    f"https://github.com/yt-dlp/yt-dlp/releases/download/{YTDLP_VERSION}/yt-dlp.exe"
)
YTDLP_EXE_SHA256 = "622ed48023cac1daa52a3bf3a6ac38f03514de214b5f0fa069389fd0f6d17e5c"
YTDLP_LATEST_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest"


def _download_file(url: str, destination: Path) -> None:
    print(f"Baixando {url} ...")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response, destination.open("wb") as out:
        shutil.copyfileobj(response, out, length=1024 * 1024)


def _download_text(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read().decode("utf-8", errors="replace")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest().lower()


def _verify_sha256(path: Path, expected_sha256: str, label: str) -> str:
    expected = expected_sha256.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError(f"Checksum SHA-256 esperado inválido para {label}: {expected_sha256!r}")
    actual = _sha256_file(path)
    if actual != expected:
        raise RuntimeError(
            f"Checksum SHA-256 inválido para {label}: esperado {expected}, obtido {actual}"
        )
    print(f"  checksum SHA-256 verificado ({label}): {actual[:16]}...")
    return actual


def _parse_sha256sums(content: str, filename: str) -> str:
    target = Path(filename).name
    target_lower = target.lower()
    fallback: str | None = None
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if not match:
            continue
        digest, entry_name = match.group(1).lower(), Path(match.group(2).strip()).name
        if entry_name == target:
            return digest
        if fallback is None and entry_name.lower() == target_lower:
            fallback = digest
    if fallback is not None:
        return fallback
    raise RuntimeError(f"Checksum SHA-256 não encontrado para {target} em SHA2-256SUMS.")


def _resolve_latest_ytdlp_tag() -> str:
    for method in ("HEAD", "GET"):
        request = urllib.request.Request(
            YTDLP_LATEST_URL,
            headers={"User-Agent": USER_AGENT},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                final_url = response.geturl()
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in {403, 405}:
                continue
            raise
        if "/releases/tag/" in final_url:
            tag = final_url.rsplit("/releases/tag/", 1)[-1].split("/", 1)[0].strip()
            if tag and re.fullmatch(r"[0-9A-Za-z._-]+", tag):
                return tag
    raise RuntimeError(f"Não foi possível determinar a tag mais recente do yt-dlp em {YTDLP_LATEST_URL}.")


def _extract_members(zip_path: Path, filenames: tuple[str, ...], dest_dir: Path) -> None:
    wanted = {name.lower(): name for name in filenames}
    found: set[str] = set()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            base = Path(info.filename).name.lower()
            if base in wanted:
                target = dest_dir / wanted[base]
                tmp_target = dest_dir / f".{wanted[base]}.tmp"
                try:
                    with zf.open(info) as src, tmp_target.open("wb") as dst:
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
                    tmp_target.replace(target)
                except Exception:
                    tmp_target.unlink(missing_ok=True)
                    raise
                found.add(base)
                print(f"  extraído: {target.name} ({target.stat().st_size / 1024 / 1024:.1f} MB)")
    missing = [orig for low, orig in wanted.items() if low not in found]
    if missing:
        raise RuntimeError(f"Arquivos não encontrados em {zip_path.name}: {', '.join(missing)}")


def ensure_vendor(*, force: bool = False, update_ytdlp: bool = False) -> None:
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)

    need_ffmpeg = force or not (VENDOR_DIR / "ffmpeg.exe").is_file() or not (VENDOR_DIR / "ffprobe.exe").is_file()
    need_deno = force or not (VENDOR_DIR / "deno.exe").is_file()
    need_ytdlp = force or update_ytdlp or not (VENDOR_DIR / "yt-dlp.exe").is_file()

    with tempfile.TemporaryDirectory(prefix="handcut-vendor-") as tmp:
        tmp_dir = Path(tmp)

        if need_ffmpeg:
            zip_path = tmp_dir / "ffmpeg.zip"
            _download_file(FFMPEG_ZIP_URL, zip_path)
            _verify_sha256(zip_path, FFMPEG_ZIP_SHA256, f"ffmpeg {FFMPEG_VERSION}")
            _extract_members(zip_path, ("ffmpeg.exe", "ffprobe.exe"), VENDOR_DIR)
        else:
            print("ffmpeg.exe e ffprobe.exe já presentes em vendor/ (mantidos).")

        if need_deno:
            zip_path = tmp_dir / "deno.zip"
            _download_file(DENO_ZIP_URL, zip_path)
            _verify_sha256(zip_path, DENO_ZIP_SHA256, f"deno {DENO_VERSION}")
            _extract_members(zip_path, ("deno.exe",), VENDOR_DIR)
        else:
            print("deno.exe já presente em vendor/ (mantido).")

        if need_ytdlp:
            target = VENDOR_DIR / "yt-dlp.exe"
            tmp_exe = tmp_dir / "yt-dlp.exe"
            if update_ytdlp:
                tag = _resolve_latest_ytdlp_tag()
                base_release = f"https://github.com/yt-dlp/yt-dlp/releases/download/{tag}"
                sums_text = _download_text(f"{base_release}/SHA2-256SUMS")
                expected_sha = _parse_sha256sums(sums_text, "yt-dlp.exe")
                _download_file(f"{base_release}/yt-dlp.exe", tmp_exe)
                _verify_sha256(tmp_exe, expected_sha, f"yt-dlp {tag}")
            else:
                _download_file(YTDLP_EXE_URL, tmp_exe)
                _verify_sha256(tmp_exe, YTDLP_EXE_SHA256, f"yt-dlp {YTDLP_VERSION}")
            shutil.move(str(tmp_exe), str(target))
            print(f"  salvo: {target.name} ({target.stat().st_size / 1024 / 1024:.1f} MB)")
        else:
            print("yt-dlp.exe já presente em vendor/ (mantido).")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Baixa ffmpeg, ffprobe, deno e yt-dlp (Windows) para vendor/.")
    parser.add_argument("--force", action="store_true", help="Baixa novamente todos os binários.")
    parser.add_argument(
        "--update-ytdlp",
        action="store_true",
        help="Atualiza sempre o yt-dlp.exe mesmo quando já existe em cache.",
    )
    args = parser.parse_args(argv)
    ensure_vendor(force=args.force, update_ytdlp=args.update_ytdlp)


if __name__ == "__main__":
    main()
