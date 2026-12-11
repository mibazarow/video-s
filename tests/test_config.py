import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from video_s.config import PROJECT_ROOT, Config


class TestConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = Config()
        self.assertEqual(cfg.root, Path.home() / "Movies" / "MONTAZ")
        self.assertEqual(cfg.model, PROJECT_ROOT / "models" / "ggml-large-v3.bin")
        self.assertTrue(cfg.vision)
        self.assertEqual(cfg.keep_default, 0.3)
        self.assertEqual(cfg.keep_logical, 0.7)

    def test_json_and_env_override(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "config.json"
            path.write_text(json.dumps({
                "root": "~/Movies/TestMontaz",
                "model": "models/test.bin",
                "vision": False,
                "offset": 2,
                "keep_default": 0.2,
                "keep_logical": 0.6,
            }), encoding="utf-8")
            with mock.patch.dict(os.environ, {"VIDEO_S_KEEP_LOGICAL": "0.9"}, clear=True):
                cfg = Config.load(path)
            self.assertEqual(cfg.root, Path.home() / "Movies" / "TestMontaz")
            self.assertEqual(cfg.model, PROJECT_ROOT / "models" / "test.bin")
            self.assertFalse(cfg.vision)
            self.assertEqual(cfg.offset, 2)
            self.assertEqual(cfg.keep_default, 0.2)
            self.assertEqual(cfg.keep_logical, 0.9)

    def test_as_dict_is_serializable(self):
        data = Config().as_dict()
        json.dumps(data)
        self.assertIsInstance(data["root"], str)
        self.assertIsInstance(data["model"], str)


if __name__ == "__main__":
    unittest.main()
