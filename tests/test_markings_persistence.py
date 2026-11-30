import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class MarkingsPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_root = tempfile.TemporaryDirectory()
        self.markings_dir = Path(self.temp_root.name) / "markings"
        self.export_dir = Path(self.temp_root.name) / "exports"
        self.temp_dir = Path(self.temp_root.name) / "temp"
        self.media_dir = Path(self.temp_root.name) / "media"
        for d in (self.markings_dir, self.export_dir, self.temp_dir, self.media_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.patchers = [
            patch.object(app, "MARKINGS_DIR", self.markings_dir),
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

    def test_compute_video_key_stability_and_youtube_priority(self):
        key_local = app.compute_video_key(
            original_name="Maringá x Cascavel JAPS.mp4",
            file_size=123456,
            duration=3600.04,
        )
        key_upload = app.compute_video_key(
            original_name="MARINGA X CASCAVEL JAPS.MP4",
            file_size=123456,
            duration=3600.02,
        )
        key_diff_size = app.compute_video_key(
            original_name="Maringá x Cascavel JAPS.mp4",
            file_size=999999,
            duration=3600.04,
        )
        key_yt_1 = app.compute_video_key(
            original_name="download-1-jogo.mp4",
            file_size=111,
            duration=100.0,
            youtube_id="dQw4w9WgXcQ",
        )
        key_yt_2 = app.compute_video_key(
            original_name="download-2-outro-nome.webm",
            file_size=999,
            duration=200.0,
            youtube_id="dQw4w9WgXcQ",
        )
        self.assertEqual(key_local, key_upload)
        self.assertEqual(len(key_local), 24)
        self.assertNotEqual(key_local, key_diff_size)
        self.assertEqual(key_yt_1, key_yt_2)
        self.assertNotEqual(key_yt_1, key_local)

    def test_read_youtube_id_extracts_id_from_info_json(self):
        info_path = self.media_dir / "download-abc.info.json"
        info_path.write_text(json.dumps({"id": "abc123XYZ", "title": "Jogo"}), encoding="utf-8")
        self.assertEqual(app.read_youtube_id([info_path]), "abc123XYZ")
        self.assertIsNone(app.read_youtube_id([]))

    def test_put_and_get_markings_preserves_custom_name_order_and_periods(self):
        key = app.compute_video_key(original_name="jogo.mp4", file_size=500, duration=600.0)
        payload = {
            "video_name": "jogo.mp4",
            "has_custom_order": True,
            "clips": [
                {"start": 120.5, "end": 135.25, "auto": False, "name": "  7 metros - Fulano  "},
                {"start": 15.0, "end": 28.0, "auto": True, "name": ""},
                {"start": 60.0, "end": 75.0, "auto": False, "name": "X" * 120},
            ],
            "analysis_periods": [
                {"start": 1800.0, "end": 3500.0},
                {"start": 60.0, "end": 1600.0},
            ],
        }
        put_resp = self.client.put(f"/api/markings/{key}", json=payload)
        self.assertEqual(put_resp.status_code, 200)
        put_summary = put_resp.get_json()
        self.assertTrue(put_summary["saved"])
        self.assertFalse(put_summary["cleared"])
        self.assertEqual(put_summary["clip_count"], 3)
        self.assertEqual(put_summary["period_count"], 2)

        get_resp = self.client.get(f"/api/markings/{key}")
        self.assertEqual(get_resp.status_code, 200)
        loaded = get_resp.get_json()
        self.assertTrue(loaded["has_custom_order"])
        self.assertEqual([c["start"] for c in loaded["clips"]], [120.5, 15.0, 60.0])
        self.assertEqual(loaded["clips"][0]["name"], "7 metros - Fulano")
        self.assertIsNone(loaded["clips"][1]["name"])
        self.assertTrue(loaded["clips"][1]["auto"])
        self.assertEqual(len(loaded["clips"][2]["name"]), 80)
        self.assertEqual(
            loaded["analysis_periods"],
            [{"start": 60.0, "end": 1600.0}, {"start": 1800.0, "end": 3500.0}],
        )

        # Salvar vazio remove o arquivo do disco
        clear_resp = self.client.put(
            f"/api/markings/{key}",
            json={"has_custom_order": True, "clips": [], "analysis_periods": []},
        )
        self.assertEqual(clear_resp.status_code, 200)
        clear_summary = clear_resp.get_json()
        self.assertTrue(clear_summary["saved"])
        self.assertTrue(clear_summary["cleared"])
        self.assertEqual(clear_summary["clip_count"], 0)
        self.assertEqual(clear_summary["period_count"], 0)
        self.assertFalse((self.markings_dir / f"{key}.json").exists())
        reloaded = self.client.get(f"/api/markings/{key}").get_json()
        self.assertEqual(reloaded["clips"], [])
        self.assertEqual(reloaded["analysis_periods"], [])
        self.assertFalse(reloaded["has_custom_order"])

    def test_markings_endpoints_reject_invalid_keys_and_intervals(self):
        self.assertEqual(self.client.get("/api/markings/not-a-hex-key!").status_code, 400)
        self.assertEqual(
            self.client.put("/api/markings/../../evil", json={"clips": []}).status_code,
            404,
        )
        self.assertEqual(
            self.client.put("/api/markings/short", json={"clips": []}).status_code,
            400,
        )
        valid_key = app.compute_video_key(original_name="a.mp4", file_size=10, duration=10.0)
        bad_clip = self.client.put(
            f"/api/markings/{valid_key}",
            json={"clips": [{"start": 20, "end": 10}], "analysis_periods": []},
        )
        self.assertEqual(bad_clip.status_code, 400)
        bad_period = self.client.put(
            f"/api/markings/{valid_key}",
            json={"clips": [], "analysis_periods": [{"start": -5, "end": 10}]},
        )
        self.assertEqual(bad_period.status_code, 400)

    def test_cleanup_does_not_delete_saved_markings(self):
        key = app.compute_video_key(original_name="partida.mp4", file_size=4096, duration=1200.0)
        self.client.put(
            f"/api/markings/{key}",
            json={
                "has_custom_order": False,
                "clips": [{"start": 10, "end": 25, "auto": False, "name": "Contra-ataque"}],
                "analysis_periods": [{"start": 0, "end": 600}],
            },
        )
        markings_file = self.markings_dir / f"{key}.json"
        self.assertTrue(markings_file.exists())

        (self.export_dir / "export-antigo.mp4").write_bytes(b"mp4")
        resp = self.client.post("/api/cleanup", json={})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(markings_file.exists())
        self.assertFalse((self.export_dir / "export-antigo.mp4").exists())

    def test_open_path_and_upload_share_same_key_and_restore_saved_markings(self):
        video_bytes = b"0123456789abcdef" * 32
        local_video = Path(self.temp_root.name) / "Londrina x Pato.mp4"
        local_video.write_bytes(video_bytes)
        fake_probe = {"duration": 900.2, "width": 1280, "height": 720}

        with patch.object(app, "probe", return_value=fake_probe):
            open_resp = self.client.post("/api/open-path", json={"path": str(local_video)})
            self.assertEqual(open_resp.status_code, 200)
            open_data = open_resp.get_json()
            video_key = open_data["video_key"]
            self.assertEqual(open_data["saved_markings"]["clips"], [])

            # Salva marcações com nome e ordem personalizada + período de análise
            save_resp = self.client.put(
                f"/api/markings/{video_key}",
                json={
                    "has_custom_order": True,
                    "clips": [
                        {"start": 300, "end": 315, "auto": False, "name": "Gol ponta esquerda"},
                        {"start": 45, "end": 60, "auto": True, "name": None},
                    ],
                    "analysis_periods": [{"start": 10, "end": 450}],
                },
            )
            self.assertEqual(save_resp.status_code, 200)

            # Reabre o mesmo vídeo via upload no navegador -> deve gerar a mesma chave e restaurar
            upload_resp = self.client.post(
                "/api/upload",
                data={"video": (io.BytesIO(video_bytes), "Londrina x Pato.mp4")},
                content_type="multipart/form-data",
            )
            self.assertEqual(upload_resp.status_code, 200)
            upload_data = upload_resp.get_json()
            self.assertEqual(upload_data["video_key"], video_key)
            restored = upload_data["saved_markings"]
            self.assertTrue(restored["has_custom_order"])
            self.assertEqual(
                [c["name"] for c in restored["clips"]],
                ["Gol ponta esquerda", None],
            )
            self.assertEqual([c["start"] for c in restored["clips"]], [300.0, 45.0])
            self.assertEqual(restored["analysis_periods"], [{"start": 10.0, "end": 450.0}])


if __name__ == "__main__":
    unittest.main()
