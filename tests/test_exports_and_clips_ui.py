import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class ExportsRetentionAndEndpointsTests(unittest.TestCase):
    def setUp(self):
        self.temp_root = tempfile.TemporaryDirectory()
        self.export_dir = Path(self.temp_root.name) / "exports"
        self.temp_dir = Path(self.temp_root.name) / "temp"
        self.media_dir = Path(self.temp_root.name) / "media"
        for d in (self.export_dir, self.temp_dir, self.media_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.patchers = [
            patch.object(app, "EXPORT_DIR", self.export_dir),
            patch.object(app, "TEMP_DIR", self.temp_dir),
            patch.object(app, "MEDIA_DIR", self.media_dir),
        ]
        for p in self.patchers:
            p.start()
        self.client = app.app.test_client()

    def tearDown(self):
        for p in reversed(self.patchers):
            p.stop()
        self.temp_root.cleanup()

    def _make_export(self, name: str, mtime: float, size: int = 2048) -> Path:
        path = self.export_dir / name
        path.write_bytes(b"x" * size)
        os.utime(path, (mtime, mtime))
        return path

    def test_list_exports_filters_72h_ignores_busy_and_sorts_oldest_first(self):
        now = 1_800_000_000.0
        self._make_export("lances-expired.mp4", now - 73 * 3600)
        self._make_export("lances-newest.mp4", now - 2 * 3600, size=4096)
        self._make_export("lances-oldest.mp4", now - 70 * 3600, size=1024)
        self._make_export("lances-middle.mp4", now - 24 * 3600, size=2048)
        (self.export_dir / "notes.txt").write_text("ignorar", encoding="utf-8")

        busy_job_id = "abcdef1234567890"
        self._make_export("lances-20261130-1630-abcdef12.mp4", now - 60)
        with app.jobs_lock:
            app.jobs[busy_job_id] = {"id": busy_job_id, "kind": "export", "status": "processing"}
        try:
            items = app.list_recent_exports(now=now)
            self.assertEqual(
                [item["name"] for item in items],
                ["lances-oldest.mp4", "lances-middle.mp4", "lances-newest.mp4"],
            )
            self.assertEqual(items[0]["download_url"], "/api/exports/lances-oldest.mp4")
            self.assertIn("KB", items[0]["size"])

            resp = self.client.get("/api/exports")
            self.assertEqual(resp.status_code, 200)
        finally:
            with app.jobs_lock:
                app.jobs.pop(busy_job_id, None)

    def test_delete_export_removes_file_blocks_busy_and_rejects_invalid_names(self):
        now = 1_800_000_000.0
        target = self._make_export("lances-20261130-1200-11223344.mp4", now - 3600)
        busy_id = "99887766aabbccdd"
        busy_file = self._make_export("lances-20261130-1205-99887766.mp4", now - 100)

        with app.jobs_lock:
            app.jobs[busy_id] = {"id": busy_id, "kind": "export", "status": "processing"}
        try:
            # Bloqueia exclusão de vídeo ainda em processamento
            conflict = self.client.delete(f"/api/exports/{busy_file.name}")
            self.assertEqual(conflict.status_code, 409)
            self.assertTrue(busy_file.exists())

            # Rejeita nome inválido / extensão fora de .mp4
            bad = self.client.delete("/api/exports/arquivo.txt")
            self.assertEqual(bad.status_code, 400)

            # Exclui arquivo válido com sucesso
            ok = self.client.delete(f"/api/exports/{target.name}")
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(ok.get_json()["deleted"], target.name)
            self.assertFalse(target.exists())

            # Segunda chamada devolve 404
            missing = self.client.delete(f"/api/exports/{target.name}")
            self.assertEqual(missing.status_code, 404)
        finally:
            with app.jobs_lock:
                app.jobs.pop(busy_id, None)

    def test_cleanup_preserves_timestamped_busy_export_and_deletes_completed_ones(self):
        done_file = self._make_export("lances-20261130-1000-aaaa1111.mp4", 1_800_000_000.0)
        busy_id = "bbbb2222cccc3333"
        busy_file = self._make_export("lances-20261130-1010-bbbb2222.mp4", 1_800_000_000.0)
        with app.jobs_lock:
            app.jobs[busy_id] = {"id": busy_id, "kind": "export", "status": "processing"}
        try:
            resp = self.client.post("/api/cleanup", json={})
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(done_file.exists())
            self.assertTrue(busy_file.exists())
        finally:
            with app.jobs_lock:
                app.jobs.pop(busy_id, None)

    def test_export_preserves_custom_non_chronological_order_and_uses_original_video_prefix(self):
        fake_video = self.media_dir / "jogo-temp.mp4"
        fake_video.write_bytes(b"video")
        app.active_media["m_custom"] = fake_video
        app.media_names["m_custom"] = "Maringá x Cascavel JAPS"
        captured_Args = {}

        self.assertEqual(
            app.export_filename_prefix("Maringá x Cascavel JAPS.webm", fake_video),
            "Maringa_x_Cascavel_JAPS",
        )
        self.assertEqual(app.export_filename_prefix("", fake_video), "jogo-temp")

        def fake_thread(*, target, args, daemon):
            captured_Args["target"] = target
            captured_Args["args"] = args

            class Dummy:
                def start(self):
                    pass

            return Dummy()

        try:
            custom_segments = [{"start": 45.0, "end": 55.0}, {"start": 10.0, "end": 20.0}, {"start": 25.0, "end": 32.0}]
            with patch("app.probe", return_value={"duration": 100.0, "width": 854, "height": 480}), \
                 patch("app.threading.Thread", side_effect=fake_thread):
                resp = self.client.post("/api/export", json={
                    "media_id": "m_custom",
                    "segments": custom_segments,
                    "margin": 2,
                    "resolution": "original",
                })
            self.assertEqual(resp.status_code, 202)
            normalized = captured_Args["args"][2]
            orig_name = captured_Args["args"][6]
            # Ordem customizada (45->55 antes de 10->20) e nome de origem preservados
            self.assertEqual(normalized, custom_segments)
            self.assertEqual(orig_name, "Maringá x Cascavel JAPS")

            # Verifica export_worker gerando concat na mesma ordem e arquivo <prefixo_original>-YYYYMMDD-HHMM-<id>.mp4
            job_id = captured_Args["args"][0]
            ffmpeg_starts = []

            def fake_run_ffmpeg(cmd, **_kwargs):
                if "-ss" in cmd:
                    ffmpeg_starts.append(float(cmd[cmd.index("-ss") + 1]))
                Path(cmd[-1]).write_bytes(b"part")
                return 0.1

            def fake_run(cmd, **_kwargs):
                Path(cmd[-1]).write_bytes(b"merged")

            with patch("app.probe", return_value={"duration": 100.0, "width": 854, "height": 480}), \
                 patch.object(app, "ADD_OUTRO", False), \
                 patch("app.run_ffmpeg", side_effect=fake_run_ffmpeg), \
                 patch("app.run", side_effect=fake_run):
                app.export_worker(job_id, fake_video, normalized, 2.0, "original", None, orig_name)

            # Com margem 2s: 43.0, 8.0, 23.0 — exatamente na ordem reordenada pelo usuário
            self.assertEqual(ffmpeg_starts, [43.0, 8.0, 23.0])
            job = app.jobs[job_id]
            self.assertEqual(job["status"], "done")
            self.assertRegex(
                job["name"],
                rf"^Maringa_x_Cascavel_JAPS-\d{{8}}-\d{{4}}-{job_id[:8]}\.mp4$",
            )
        finally:
            app.active_media.pop("m_custom", None)
            app.media_names.pop("m_custom", None)
            if "args" in captured_Args:
                app.jobs.pop(captured_Args["args"][0], None)

    def test_index_renders_selection_button_and_available_exports_panel(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        for token in (
            'class="sidebar-column"',
            'id="select-clips-button"',
            'Selecionar lances',
            'id="exports-panel"',
            'DISPONÍVEIS PARA BAIXAR',
            'id="exports-list"',
            'id="exports-count"',
        ):
            self.assertIn(token, html)


if __name__ == "__main__":
    unittest.main()
