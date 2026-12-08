import json
import tempfile
import unittest
from pathlib import Path

from video_s.state import JobState, StateTransitionError, hash_file


class TestTransitions(unittest.TestCase):
    def test_legal_transition(self):
        s = JobState(name="15", source_path="/tmp/15.mp4")
        s.transition("PROBE_READY", "probe ok")
        self.assertEqual(s.stage, "PROBE_READY")

    def test_illegal_transition(self):
        s = JobState(name="15", source_path="/tmp/15.mp4")
        with self.assertRaises(StateTransitionError):
            s.transition("PLAN_APPROVED", "skip")

    def test_rollback_to_storyboard(self):
        s = JobState(name="15", source_path="/tmp/15.mp4", stage="PLAN_APPROVED")
        s.transition("STORYBOARD", "transcript changed")
        self.assertEqual(s.stage, "STORYBOARD")


class TestSaveLoad(unittest.TestCase):
    def test_atomic_save_load(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            s = JobState(name="15", source_path="/tmp/15.mp4")
            s.save(work)
            loaded = JobState.load(work)
            self.assertEqual(loaded.name, "15")
            self.assertEqual(loaded.stage, "NEW")
            self.assertEqual(loaded.mode, "montage")

    def test_load_missing_raises(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                JobState.load(td)


class TestApproval(unittest.TestCase):
    def test_approval_hash_verified(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.md"
            p.write_text("plan content", encoding="utf-8")
            s = JobState(name="15", source_path="/tmp/15.mp4")
            s.approve("plan", p)
            self.assertTrue(s.verify_approval("plan", p))
            p.write_text("tampered", encoding="utf-8")
            self.assertFalse(s.verify_approval("plan", p))

    def test_plan_invalidated_when_transcript_changes(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            plan = work / "plan.md"
            plan.write_text("plan", encoding="utf-8")
            rev = work / "source.rev-1.srt"
            rev.write_text("1\n00:00:01,000 --> 00:00:02,000\nhello\n", encoding="utf-8")
            s = JobState(name="15", source_path="/tmp/15.mp4", stage="PLAN_APPROVED")
            s.approve("plan", plan)
            s.transcript_changed(rev)
            self.assertEqual(s.stage, "STORYBOARD")
            self.assertNotIn("plan", s.approvals)
            self.assertEqual(s.artifacts["transcript"]["sha256"], hash_file(rev))


if __name__ == "__main__":
    unittest.main()
