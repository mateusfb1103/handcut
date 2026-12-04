import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import app
import build


class VersionParsingTests(unittest.TestCase):
    def test_is_newer_version_handles_semver_prefixes_and_prereleases(self):
        self.assertTrue(app.is_newer_version("1.3.0", "1.2.0"))
        self.assertTrue(app.is_newer_version("v1.10.0", "1.2.0"))
        self.assertTrue(app.is_newer_version("1.2.1", "v1.2.0"))
        self.assertTrue(app.is_newer_version("1.2.0", "1.2.0-beta.1"))
        self.assertTrue(app.is_newer_version("1.2.0-beta.2", "1.2.0-beta.1"))

        self.assertFalse(app.is_newer_version("1.2.0", "1.2.0"))
        self.assertFalse(app.is_newer_version("v1.2.0", "1.2"))
        self.assertFalse(app.is_newer_version("1.1.9", "1.2.0"))
        self.assertFalse(app.is_newer_version("1.2.0-rc.1", "1.2.0"))
        self.assertFalse(app.is_newer_version("invalida", "1.2.0"))
        self.assertFalse(app.is_newer_version(None, "1.2.0"))

    def test_load_app_version_reads_bundled_version_file_with_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with patch.object(app, "RESOURCE_DIR", tmp_dir):
                self.assertEqual(app._load_app_version(), app.DEFAULT_APP_VERSION)
                (tmp_dir / "VERSION").write_text("v1.4.2\n", encoding="utf-8")
                self.assertEqual(app._load_app_version(), "1.4.2")


class VersionCheckEndpointTests(unittest.TestCase):
    def setUp(self):
        app.reset_version_check_cache()
        self.client = app.app.test_client()

    def tearDown(self):
        app.reset_version_check_cache()

    def test_version_check_when_up_to_date(self):
        mock_release = {
            "latest_version": "1.2.0",
            "release_url": "https://github.com/mateusfb1103/handcut/releases/tag/v1.2.0",
            "download_url": "https://github.com/mateusfb1103/handcut/releases/download/v1.2.0/Handcut-Setup.exe",
        }
        with patch.object(app, "APP_VERSION", "1.2.0"), \
             patch.object(app, "fetch_latest_release", return_value=mock_release) as mock_fetch:
            resp = self.client.get("/api/version-check")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertTrue(data["checked"])
            self.assertEqual(data["status"], "ok")
            self.assertFalse(data["update_available"])
            self.assertEqual(data["current_version"], "1.2.0")
            self.assertEqual(data["latest_version"], "1.2.0")

            # Segunda chamada dentro do TTL usa cache sem nova consulta externa
            resp_cached = self.client.get("/api/version-check")
            self.assertEqual(resp_cached.status_code, 200)
            self.assertEqual(mock_fetch.call_count, 1)

    def test_version_check_when_newer_version_available(self):
        mock_release = {
            "latest_version": "1.3.0",
            "release_url": "https://github.com/mateusfb1103/handcut/releases/tag/v1.3.0",
            "download_url": "https://github.com/mateusfb1103/handcut/releases/download/v1.3.0/Handcut-Setup.exe",
        }
        with patch.object(app, "APP_VERSION", "1.2.0"), \
             patch.object(app, "fetch_latest_release", return_value=mock_release):
            resp = self.client.get("/api/version-check")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertTrue(data["checked"])
            self.assertEqual(data["status"], "ok")
            self.assertTrue(data["update_available"])
            self.assertEqual(data["latest_version"], "1.3.0")
            self.assertEqual(data["download_url"], mock_release["download_url"])

    def test_version_check_fails_silently_when_offline(self):
        with patch.object(app, "APP_VERSION", "1.2.0"), \
             patch.object(app, "fetch_latest_release", return_value=None) as mock_fetch:
            resp = self.client.get("/api/version-check")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertFalse(data["checked"])
            self.assertEqual(data["status"], "offline")
            self.assertFalse(data["update_available"])
            self.assertIsNone(data["latest_version"])
            self.assertEqual(data["download_url"], app.GITHUB_RELEASES_PAGE_URL)

            # Falha também fica cacheada temporariamente; force=1 permite reconsulta
            self.client.get("/api/version-check")
            self.assertEqual(mock_fetch.call_count, 1)
            self.client.get("/api/version-check?force=1")
            self.assertEqual(mock_fetch.call_count, 2)

    def test_fetch_latest_release_sanitizes_urls_and_skips_prerelease_and_network_errors(self):
        payload = {
            "tag_name": "v1.3.0",
            "draft": False,
            "prerelease": False,
            "html_url": "https://evil.example/fake",
            "assets": [
                {"name": "Handcut-Setup.exe", "browser_download_url": "https://evil.example/evil.exe"},
            ],
        }
        fake_response = MagicMock()
        fake_response.__enter__.return_value = io.BytesIO(json.dumps(payload).encode("utf-8"))
        with patch("app.urllib.request.urlopen", return_value=fake_response):
            info = app.fetch_latest_release(timeout=1.0)
            self.assertIsNotNone(info)
            self.assertEqual(info["latest_version"], "1.3.0")
            self.assertEqual(info["release_url"], app.GITHUB_RELEASES_PAGE_URL)
            self.assertEqual(info["download_url"], app.GITHUB_RELEASES_PAGE_URL)

        prerelease_payload = {"tag_name": "v1.4.0-rc.1", "draft": False, "prerelease": True}
        fake_pre = MagicMock()
        fake_pre.__enter__.return_value = io.BytesIO(json.dumps(prerelease_payload).encode("utf-8"))
        with patch("app.urllib.request.urlopen", return_value=fake_pre):
            self.assertIsNone(app.fetch_latest_release(timeout=1.0))

        with patch("app.urllib.request.urlopen", side_effect=OSError("sem rede")):
            self.assertIsNone(app.fetch_latest_release(timeout=1.0))

    def test_index_and_maintenance_expose_app_version_and_update_banner(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        html = home.get_data(as_text=True)
        for token in (
            'id="update-banner"',
            'id="update-banner-text"',
            'id="update-banner-link"',
            'id="update-banner-dismiss"',
            f"Handcut v{app.APP_VERSION}",
        ):
            self.assertIn(token, html)

        with patch.object(app, "ytdlp_version", return_value="2026.11.23"):
            maint = self.client.get("/api/maintenance")
            self.assertEqual(maint.status_code, 200)
            self.assertEqual(maint.get_json()["app_version"], app.APP_VERSION)


class ThirdPartyLicensesPackagingTests(unittest.TestCase):
    def test_required_license_files_exist_with_expected_contents(self):
        for path in (*build.MODEL_LICENSE_FILES, *build.THIRD_PARTY_LICENSE_FILES):
            self.assertTrue(path.is_file(), msg=f"Arquivo de licença ausente: {path}")
            self.assertGreater(path.stat().st_size, 100, msg=f"Arquivo de licença vazio: {path}")

        notices = build.THIRD_PARTY_NOTICES_PATH.read_text(encoding="utf-8")
        for expected in ("FFmpeg", "GPLv3", "Deno", "MIT", "yt-dlp", "Unlicense", "YOLOX-s", "Apache"):
            self.assertIn(expected, notices)

        gpl = (build.LICENSES_DIR / "LICENSE-FFMPEG-GPLv3.txt").read_text(encoding="utf-8")
        self.assertIn("GNU GENERAL PUBLIC LICENSE", gpl)
        self.assertIn("Version 3, 29 June 2007", gpl)

        mit = (build.LICENSES_DIR / "LICENSE-DENO-MIT.txt").read_text(encoding="utf-8")
        self.assertIn("MIT License", mit)
        self.assertIn("Deno authors", mit)

        unlicense = (build.LICENSES_DIR / "LICENSE-YTDLP-UNLICENSE.txt").read_text(encoding="utf-8")
        self.assertIn("unlicense.org", unlicense)

    def test_stage_license_files_copies_all_attributions_to_dist_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist_app = Path(tmp) / "Handcut"
            dist_app.mkdir()
            build.stage_license_files(dist_app)
            self.assertTrue((dist_app / "THIRD_PARTY_NOTICES.txt").is_file())
            for name in (
                "LICENSE-FFMPEG-GPLv3.txt",
                "LICENSE-DENO-MIT.txt",
                "LICENSE-YTDLP-UNLICENSE.txt",
                "LICENSE-YOLOX.txt",
                "NOTICE",
            ):
                self.assertTrue((dist_app / "licenses" / name).is_file(), msg=f"Faltou {name} em dist/Handcut/licenses")

    def test_installer_and_release_workflow_include_licenses_and_version_flag(self):
        root = Path(app.ROOT)
        iss = (root / "installer" / "handcut-installer.iss").read_text(encoding="utf-8")
        workflow = (root / ".github" / "workflows" / "release-windows.yml").read_text(encoding="utf-8")
        for expected in (
            "..\\THIRD_PARTY_NOTICES.txt",
            "..\\licenses\\*",
            "..\\models\\LICENSE-YOLOX.txt",
            "..\\models\\NOTICE",
        ):
            self.assertIn(expected, iss)
        self.assertIn('--version "$env:APP_VERSION"', workflow)


if __name__ == "__main__":
    unittest.main()
