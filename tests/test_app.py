import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from video_s.app import run
from video_s.config import Config


class TestApp(unittest.TestCase):
    def test_run_calls_planning_then_postprod(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "lesson.mp4"
            source.write_bytes(b"x")
            cfg = Config(root=root, offset=3, keep_default=0.3, keep_logical=0.7)
            cfg.model = Path("/tmp/model.bin")
            with mock.patch("video_s.app.Pipeline") as pipeline_cls, \
                 mock.patch("video_s.app.postprod.run") as post_run:
                pipeline_cls.return_value.run.return_value = {"stage": "PLAN_APPROVED"}
                post_run.return_value = {"final": {"path": str(root / "OUT" / "video-final.mp4")}}
                with mock.patch.dict(os.environ, {}, clear=False):
                    result = run(source, cfg, answers=lambda prompt: "да", brief="не резать откаты")
            args, kwargs = pipeline_cls.call_args
            self.assertEqual(args[0], root.resolve())
            self.assertEqual(args[1], source.resolve())
            self.assertEqual(args[2], root.resolve() / "work" / "lesson")
            self.assertIn("llm", kwargs)
            self.assertTrue(callable(kwargs["answers"]))
            self.assertEqual(kwargs["brief"], "не резать откаты")
            brief_file = root.resolve() / "work" / "lesson" / "brief.txt"
            self.assertEqual(brief_file.read_text(encoding="utf-8"), "не резать откаты")
            post_run.assert_called_once_with(
                source.resolve(), root.resolve(), offset=3, remove_silence=True,
                remove_coughs=True, keep_default=0.3, keep_logical=0.7,
            )
            self.assertEqual(result["plan"]["stage"], "PLAN_APPROVED")
            self.assertIn("final", result["postprod"])

    def test_missing_source_raises(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                run(Path(td) / "missing.mp4", Config(root=Path(td)))


if __name__ == "__main__":
    unittest.main()


class TestBriefChange(unittest.TestCase):
    def test_changed_brief_archives_old_job(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "lesson.mp4"
            source.write_bytes(b"x")
            work = root / "work" / "lesson"
            work.mkdir(parents=True)
            (work / "state.json").write_text("{}", encoding="utf-8")
            (work / "brief.txt").write_text("старый бриф", encoding="utf-8")
            cfg = Config(root=root)
            cfg.model = Path("/tmp/model.bin")
            with mock.patch("video_s.app.Pipeline") as pipeline_cls, \
                 mock.patch("video_s.app.postprod.run") as post_run, \
                 mock.patch.dict(os.environ, {}, clear=False):
                pipeline_cls.return_value.run.return_value = {"stage": "PLAN_APPROVED"}
                post_run.return_value = {"final": {"path": "/tmp/final.mp4"}}
                run(source, cfg, answers=lambda prompt: "да", brief="новый бриф")
            archived = [p for p in (root / "work").iterdir() if p.name.startswith(".lesson-prev-")]
            self.assertEqual(len(archived), 1)
            self.assertEqual((root / "work" / "lesson" / "brief.txt").read_text(encoding="utf-8"),
                             "новый бриф")
