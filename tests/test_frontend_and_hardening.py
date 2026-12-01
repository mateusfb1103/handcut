import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


def _find_media_tool(name: str) -> str | None:
    suffix = ".exe" if os.name == "nt" else ""
    bundled = Path(app.ROOT) / "vendor" / f"{name}{suffix}"
    if bundled.is_file():
        return str(bundled)
    return shutil.which(name)


class FrontendJavaScriptTests(unittest.TestCase):
    def test_app_js_syntax_and_unit_suites(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js não disponível para verificar static/app.js")
        root = Path(app.ROOT)
        for cmd in (
            [node, "--check", str(root / "static" / "app.js")],
            [node, str(root / "tests" / "js" / "test_clip_features.js")],
            [node, str(root / "tests" / "js" / "test_clip_window.js")],
        ):
            res = subprocess.run(cmd, cwd=root, capture_output=True, text=True)
            self.assertEqual(
                res.returncode,
                0,
                msg=f"Falha em {' '.join(cmd)}:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}",
            )


class PackagingConfigTests(unittest.TestCase):
    def test_inno_setup_output_filename_matches_release_workflow_glob(self):
        root = Path(app.ROOT)
        iss = (root / "installer" / "handcut-installer.iss").read_text(encoding="utf-8")
        workflow = (root / ".github" / "workflows" / "release-windows.yml").read_text(encoding="utf-8")
        self.assertRegex(iss, r"(?m)^OutputDir=\.\.\\dist\\installer\s*$")
        self.assertRegex(iss, r"(?m)^OutputBaseFilename=Handcut-Setup\s*$")
        self.assertIn("dist/installer/*", workflow)


class SecurityAndValidationHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temp_root = tempfile.TemporaryDirectory()
        self.media_dir = Path(self.temp_root.name) / "media"
        self.export_dir = Path(self.temp_root.name) / "exports"
        self.temp_dir = Path(self.temp_root.name) / "temp"
        self.markings_dir = Path(self.temp_root.name) / "markings"
        for d in (self.media_dir, self.export_dir, self.temp_dir, self.markings_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.patchers = [
            patch.object(app, "MEDIA_DIR", self.media_dir),
            patch.object(app, "EXPORT_DIR", self.export_dir),
            patch.object(app, "TEMP_DIR", self.temp_dir),
            patch.object(app, "MARKINGS_DIR", self.markings_dir),
        ]
        for p in self.patchers:
            p.start()
        self.client = app.app.test_client()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self.temp_root.cleanup()

    def test_security_headers_and_local_origin_csrf_guard(self):
        home = self.client.get("/")
        self.assertEqual(home.status_code, 200)
        self.assertEqual(home.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(home.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(home.headers.get("Referrer-Policy"), "no-referrer")

        # Bloqueia mutações cross-origin / DNS rebinding / Origin null
        for headers in (
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Host": "evil-rebind.example:5000"},
        ):
            r_up = self.client.post("/api/update-ytdlp", headers=headers)
            self.assertEqual(r_up.status_code, 403, msg=f"Esperado 403 para {headers}")
            r_clean = self.client.post("/api/cleanup", json={}, headers=headers)
            self.assertEqual(r_clean.status_code, 403, msg=f"Esperado 403 em cleanup para {headers}")

        # Mesma origem local deve funcionar normalmente
        ok = self.client.post(
            "/api/cleanup",
            json={},
            headers={"Host": "localhost", "Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"},
        )
        self.assertEqual(ok.status_code, 200)

    def test_export_rejects_non_finite_margin_and_segment_bounds(self):
        fake_video = self.media_dir / "amostra.mp4"
        fake_video.write_bytes(b"mp4")
        with app.media_lock:
            app.active_media["m_nan"] = fake_video
            app.media_names["m_nan"] = "Amostra"
        try:
            with patch("app.probe", return_value={"duration": 60.0, "width": 640, "height": 360}):
                for payload in (
                    {"media_id": "m_nan", "segments": [{"start": 1, "end": 5}], "margin": "NaN"},
                    {"media_id": "m_nan", "segments": [{"start": 1, "end": 5}], "margin": "Infinity"},
                    {"media_id": "m_nan", "segments": [{"start": "NaN", "end": 5}], "margin": 1},
                    {"media_id": "m_nan", "segments": [{"start": 1, "end": "Infinity"}], "margin": 1},
                    {"media_id": "m_nan", "segments": [{"start": 60.0, "end": 65.0}], "margin": 1},
                ):
                    resp = self.client.post("/api/export", json=payload)
                    self.assertEqual(resp.status_code, 400, msg=f"Esperado 400 para {payload}")
        finally:
            with app.media_lock:
                app.active_media.pop("m_nan", None)
                app.media_names.pop("m_nan", None)

    def test_add_job_prunes_old_completed_jobs_and_keeps_processing_ones(self):
        created_ids: list[str] = []
        snapshot = dict(app.jobs)
        try:
            with app.jobs_lock:
                app.jobs.clear()
            active_id = app.add_job("export")
            created_ids.append(active_id)
            for _ in range(app.MAX_COMPLETED_JOBS + 10):
                jid = app.add_job("export")
                created_ids.append(jid)
                app.finish_job(jid, status="done")

            with app.jobs_lock:
                self.assertIn(active_id, app.jobs)
                self.assertLessEqual(len(app.jobs), app.MAX_COMPLETED_JOBS)
                done_count = sum(1 for item in app.jobs.values() if item.get("status") == "done")
                self.assertGreaterEqual(done_count, 50)
        finally:
            with app.jobs_lock:
                app.jobs.clear()
                app.jobs.update(snapshot)


class IsolatedEndToEndExportFlowTests(unittest.TestCase):
    def setUp(self):
        self.ffmpeg = _find_media_tool("ffmpeg")
        self.ffprobe = _find_media_tool("ffprobe")
        if not self.ffmpeg or not self.ffprobe:
            self.skipTest("ffmpeg/ffprobe indisponíveis no ambiente")

        self.temp_root = tempfile.TemporaryDirectory()
        root = Path(self.temp_root.name)
        self.inputs_dir = root / "inputs"
        self.media_dir = root / "media"
        self.export_dir = root / "exports"
        self.temp_dir = root / "temp"
        self.markings_dir = root / "markings"
        self.log_file = root / "handcut.log"
        for d in (self.inputs_dir, self.media_dir, self.export_dir, self.temp_dir, self.markings_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.patchers = [
            patch.object(app, "MEDIA_DIR", self.media_dir),
            patch.object(app, "EXPORT_DIR", self.export_dir),
            patch.object(app, "TEMP_DIR", self.temp_dir),
            patch.object(app, "MARKINGS_DIR", self.markings_dir),
            patch.object(app, "LOG_FILE", self.log_file),
        ]
        for p in self.patchers:
            p.start()
        self.client = app.app.test_client()
        self.created_media_ids: list[str] = []
        self.created_job_ids: list[str] = []

    def tearDown(self):
        with app.media_lock:
            for mid in self.created_media_ids:
                app.active_media.pop(mid, None)
                app.media_names.pop(mid, None)
                app.media_sources.pop(mid, None)
        with app.jobs_lock:
            for jid in self.created_job_ids:
                app.jobs.pop(jid, None)
        for p in reversed(self.patchers):
            p.stop()
        self.temp_root.cleanup()

    def _run_ffmpeg(self, args: list[str]) -> None:
        subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)

    def _ffprobe(self, video: Path) -> dict:
        res = subprocess.run(
            [
                self.ffprobe, "-v", "error", "-show_entries",
                "format=duration:stream=codec_type,codec_name,width,height",
                "-of", "json", str(video),
            ],
            capture_output=True, text=True, check=True,
        )
        return json.loads(res.stdout)

    def test_open_markings_upload_export_delete_and_cleanup_with_real_ffmpeg(self):
        video_audio = self.inputs_dir / "Maringá x Cascavel Smoke.mp4"
        video_silent = self.inputs_dir / "Sem Audio Smoke.mp4"

        self._run_ffmpeg([
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=8",
            "-ac", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-shortest", str(video_audio),
        ])
        self._run_ffmpeg([
            "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=6",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-an", str(video_silent),
        ])

        # 1. Abertura local + streaming parcial (Range 206)
        open_resp = self.client.post("/api/open-path", json={"path": str(video_audio)})
        self.assertEqual(open_resp.status_code, 200)
        opened = open_resp.get_json()
        self.created_media_ids.append(opened["media_id"])
        video_key = opened["video_key"]
        range_resp = self.client.get(
            f"/api/media/{opened['media_id']}", headers={"Range": "bytes=0-255"}
        )
        self.assertEqual(range_resp.status_code, 206)
        self.assertEqual(len(range_resp.data), 256)
        range_resp.close()

        # 2. Persistência de marcações (nome customizado, ordem customizada e período)
        put_resp = self.client.put(
            f"/api/markings/{video_key}",
            json={
                "has_custom_order": True,
                "clips": [
                    {"start": 5.0, "end": 7.0, "auto": False, "name": "7 metros - Smoke"},
                    {"start": 1.0, "end": 3.0, "auto": True, "name": None},
                ],
                "analysis_periods": [{"start": 0.5, "end": 7.5}],
            },
        )
        self.assertEqual(put_resp.status_code, 200)

        # 3. Reabertura via upload compartilha video_key e restaura marcações
        upload_resp = self.client.post(
            "/api/upload",
            data={"video": (io.BytesIO(video_audio.read_bytes()), video_audio.name)},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_resp.status_code, 200)
        uploaded = upload_resp.get_json()
        self.created_media_ids.append(uploaded["media_id"])
        self.assertEqual(uploaded["video_key"], video_key)
        self.assertTrue(uploaded["saved_markings"]["has_custom_order"])
        self.assertEqual(
            [c["name"] for c in uploaded["saved_markings"]["clips"]],
            ["7 metros - Smoke", None],
        )

        # 4. Exportação real com FFmpeg na ordem personalizada
        job1 = app.add_job("export")
        self.created_job_ids.append(job1)
        app.export_worker(
            job1, video_audio, [{"start": 5.0, "end": 7.0}, {"start": 1.0, "end": 3.0}],
            0.5, "original", None, "Maringá x Cascavel Smoke",
        )
        self.assertEqual(app.jobs[job1]["status"], "done", msg=app.jobs[job1])
        exp1_name = app.jobs[job1]["name"]
        self.assertTrue(exp1_name.startswith("Maringa_x_Cascavel_Smoke-"))
        probe1 = self._ffprobe(self.export_dir / exp1_name)
        streams1 = {s["codec_type"]: s["codec_name"] for s in probe1["streams"]}
        self.assertEqual(streams1.get("video"), "h264")
        self.assertEqual(streams1.get("audio"), "aac")

        # 5. Exportação de vídeo sem áudio com resolução > fonte (não amplia)
        open_silent = self.client.post("/api/open-path", json={"path": str(video_silent)}).get_json()
        self.created_media_ids.append(open_silent["media_id"])
        job2 = app.add_job("export")
        self.created_job_ids.append(job2)
        app.export_worker(
            job2, video_silent, [{"start": 1.0, "end": 4.0}],
            0.5, "720", None, "Sem Audio Smoke",
        )
        self.assertEqual(app.jobs[job2]["status"], "done", msg=app.jobs[job2])
        exp2_name = app.jobs[job2]["name"]
        probe2 = self._ffprobe(self.export_dir / exp2_name)
        v2 = next(s for s in probe2["streams"] if s["codec_type"] == "video")
        self.assertEqual(int(v2["height"]), 180)

        # 6. Exclusão individual e cleanup preservando vídeo ativo e markings/
        del_resp = self.client.delete(f"/api/exports/{exp1_name}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse((self.export_dir / exp1_name).exists())

        clean_resp = self.client.post("/api/cleanup", json={"keep_media_id": uploaded["media_id"]})
        self.assertEqual(clean_resp.status_code, 200)
        self.assertFalse((self.export_dir / exp2_name).exists())
        self.assertTrue((self.markings_dir / f"{video_key}.json").is_file())


if __name__ == "__main__":
    unittest.main()
