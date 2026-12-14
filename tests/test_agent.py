import contextlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

from video_s.agent import (AgentError, ReviewNeeded, ask_stop, cmd_status,
                           cmd_storyboard_import, cmd_storyboard_input, locate,
                           stage_at_least)
from video_s.state import JobState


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


class TestStoryboardImport(unittest.TestCase):
    def make_job(self, td):
        root = Path(td)
        source = root / "video.mp4"
        source.write_bytes(b"")
        work = root / "work" / "video"
        (work / "transcript").mkdir(parents=True)
        segments = [{"id": i, "start": (i - 1) * 5.0, "end": i * 5.0,
                     "text": f"текст {i}"} for i in range(1, 21)]
        (work / "transcript" / "source.json").write_text(
            json.dumps({"segments": segments}, ensure_ascii=False), encoding="utf-8")
        (work / "probe.json").write_text(
            json.dumps({"duration_s": 100.0, "fps": 30.0, "width": 1920, "height": 1080}),
            encoding="utf-8")
        JobState(name="video", source_path=str(source), stage="TRANSCRIPT_APPROVED").save(work)
        return root, work

    def test_input_then_valid_import(self):
        with tempfile.TemporaryDirectory() as td:
            root, work = self.make_job(td)
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_storyboard_input(Namespace(root=td, source=None, brief="", force=False))
            agent_json = work / "storyboard" / "agent_storyboard.json"
            agent_json.write_text(json.dumps({
                "blocks": [{"from_seg": 1, "to_seg": 20, "verdict": "keep",
                            "quote_first": "текст 1", "quote_last": "текст 20",
                            "reason": "тест"}]
            }, ensure_ascii=False), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_storyboard_import(Namespace(root=td, source=None, brief="", force=False))
            state = JobState.load(work)
            self.assertEqual(state.stage, "STORYBOARD")
            self.assertTrue((work / "storyboard" / "storyboard.json").exists())
            self.assertTrue((work / "storyboard" / "storyboard.md").exists())

    def test_invalid_quotes_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root, work = self.make_job(td)
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_storyboard_input(Namespace(root=td, source=None, brief="", force=False))
            (work / "storyboard" / "agent_storyboard.json").write_text(json.dumps({
                "blocks": [{"from_seg": 1, "to_seg": 20, "verdict": "cut",
                            "quote_first": "нет такой цитаты", "quote_last": "текст 20",
                            "reason": "тест"}]
            }, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(AgentError):
                cmd_storyboard_import(Namespace(root=td, source=None, brief="", force=False))
            self.assertEqual(JobState.load(work).stage, "TRANSCRIPT_APPROVED")


if __name__ == "__main__":
    unittest.main()
