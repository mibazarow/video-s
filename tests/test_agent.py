import contextlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

from video_s.agent import (AgentError, ReviewNeeded, ask_stop, cmd_status, locate,
                           stage_at_least)


class TestLocate(unittest.TestCase):
    def test_one_mp4(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "video.mp4").write_bytes(b"")
            (root / "VIDEO_AGENTS.md").write_text("x", encoding="utf-8")
            found_root, source, work = locate(str(root), None)
            self.assertEqual(found_root, root.resolve())
            self.assertEqual(source.name, "video.mp4")
            self.assertEqual(work, root.resolve() / "work" / "video")

    def test_no_mp4(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(AgentError):
                locate(td, None)

    def test_two_mp4(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.mp4").write_bytes(b"")
            (root / "b.mp4").write_bytes(b"")
            with self.assertRaises(AgentError):
                locate(td, None)


class TestStages(unittest.TestCase):
    def test_order(self):
        self.assertTrue(stage_at_least(SimpleNamespace(stage="STORYBOARD"), "TRANSCRIPT_APPROVED"))
        self.assertFalse(stage_at_least(SimpleNamespace(stage="STORYBOARD"), "PLAN_DRAFT"))

    def test_ask_stop(self):
        with self.assertRaises(ReviewNeeded):
            ask_stop("вопрос")


class TestStatus(unittest.TestCase):
    def test_no_state(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "video.mp4").write_bytes(b"")
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                cmd_status(Namespace(root=td, source=None))
            line = next(l for l in buffer.getvalue().splitlines() if l.startswith("SUMMARY "))
            payload = json.loads(line[len("SUMMARY "):])
            self.assertIsNone(payload["stage"])
            self.assertEqual(payload["next"], "prepare")


if __name__ == "__main__":
    unittest.main()
