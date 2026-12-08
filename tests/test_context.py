import json
import tempfile
import unittest
from pathlib import Path

from video_s.context import (
    ContextProfile,
    UsageTracker,
    build_checkpoint,
    write_checkpoint,
    verify_checkpoint,
    rebuild_messages,
    compact_if_needed,
)
from video_s.gates import GateResult
from video_s.journal import Journal
from video_s.state import JobState, hash_file


def make_state(work_dir, stage="PLAN_APPROVED"):
    plan = Path(work_dir) / "plan.md"
    plan.write_text("plan content", encoding="utf-8")
    s = JobState(name="15", source_path="/tmp/15.mp4", stage="NEW")
    journal = Journal(work_dir)
    for to in ["PROBE_READY", "TRANSCRIBED", "TRANSCRIPT_REVIEW", "TRANSCRIPT_APPROVED",
               "STORYBOARD", "STORYBOARD_APPROVED", "PLAN_DRAFT", "PLAN_APPROVED"]:
        s.transition(to, "test", journal)
    for i in range(1, 7):
        s.record_gate(GateResult(i, True, "ok"), journal)
    s.approve("plan", plan, journal)
    s.save(work_dir)
    return s, journal, plan


class TestUsageTracker(unittest.TestCase):
    def setUp(self):
        self.profile = ContextProfile(window_tokens=8000)

    def test_ok_below_warn(self):
        u = UsageTracker()
        u.add(1000, 1000)
        self.assertEqual(u.level(self.profile), "ok")

    def test_warn_at_60_percent(self):
        u = UsageTracker()
        u.add(2400, 2400)
        self.assertEqual(u.level(self.profile), "warn")

    def test_compact_at_80_percent(self):
        u = UsageTracker()
        u.add(3200, 3200)
        self.assertEqual(u.level(self.profile), "compact")

    def test_emergency_at_95_percent(self):
        u = UsageTracker()
        u.add(3800, 3800)
        self.assertEqual(u.level(self.profile), "emergency")

    def test_total_and_ratio(self):
        u = UsageTracker()
        u.add(100, 200)
        u.add(50, 50)
        self.assertEqual(u.total, 400)
        self.assertAlmostEqual(u.ratio(self.profile), 0.05)


class TestCompaction(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.work = Path(self.td.name)
        self.state, self.journal, self.plan = make_state(self.work)
        self.profile = ContextProfile(window_tokens=8000)

    def tearDown(self):
        self.td.cleanup()

    def _turns(self, n=6):
        return [{"role": "user", "content": f"turn {i}"} for i in range(n)]

    def test_compact_writes_checkpoint_and_persists(self):
        usage = UsageTracker()
        usage.add(3250, 3250)
        self.assertEqual(usage.level(self.profile), "compact")
        result = compact_if_needed(
            self.work, self.state, self.journal, self.profile, usage,
            self._turns(6), "open question?", "verify_edges", True,
        )
        self.assertTrue(result["compacted"])
        self.assertEqual(result["level"] if "level" in result else "compact", "compact")
        path = Path(result["checkpoint"])
        self.assertTrue(path.exists())
        self.assertEqual(path.name, "compact-1.md")
        self.assertLessEqual(len(path.read_bytes()), 2048)
        text = path.read_text(encoding="utf-8")
        self.assertIn("stage: PLAN_APPROVED", text)
        self.assertIn(f"plan_sha256: {hash_file(self.plan)}", text)
        self.assertEqual(self.state.compact_count, 1)
        loaded = JobState.load(self.work)
        self.assertEqual(loaded.compact_count, 1)
        ok, mismatches = verify_checkpoint(text, loaded)
        self.assertTrue(ok, mismatches)
        self.assertEqual(result["mismatches_before"], [])
        self.assertEqual(result["mismatches_after"], [])
        self.assertEqual(result["turn_count"], 4)
        messages = result["messages"]
        self.assertEqual(len(messages), 6)
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[1]["role"], "system")
        self.assertEqual(messages[2]["content"], "turn 2")
        self.assertEqual(messages[5]["content"], "turn 5")

    def test_tampered_journal_state_wins(self):
        self.journal.append("transition", from_stage="PLAN_APPROVED", to_stage="NEW", reason="tamper")
        usage = UsageTracker()
        usage.add(3250, 3250)
        result = compact_if_needed(
            self.work, self.state, self.journal, self.profile, usage,
            self._turns(6), "open question?", "verify_edges", True,
        )
        self.assertTrue(result["compacted"])
        text = Path(result["checkpoint"]).read_text(encoding="utf-8")
        self.assertIn("stage: PLAN_APPROVED", text)
        self.assertNotIn("stage: NEW", text)
        self.assertTrue(result["mismatches_before"])
        self.assertTrue(any("stage" in m for m in result["mismatches_before"]))
        self.assertEqual(result["mismatches_after"], [])
        ok, _ = verify_checkpoint(text, self.state)
        self.assertTrue(ok)

    def test_verify_detects_tampered_stage(self):
        text = "state: NEW\nplan_sha256: none\ngates: 1=ok\ntranscript_sha256: none\n"
        ok, mismatches = verify_checkpoint(text, self.state)
        self.assertFalse(ok)
        self.assertTrue(any("stage" in m for m in mismatches))

    def test_emergency_deferred_without_tool_boundary(self):
        usage = UsageTracker()
        usage.add(3850, 3850)
        self.assertEqual(usage.level(self.profile), "emergency")
        result = compact_if_needed(
            self.work, self.state, self.journal, self.profile, usage,
            self._turns(6), "q", "next", False,
        )
        self.assertFalse(result["compacted"])
        self.assertTrue(result.get("deferred"))
        self.assertEqual(result["level"], "emergency")

    def test_emergency_compacts_at_tool_boundary(self):
        usage = UsageTracker()
        usage.add(3850, 3850)
        result = compact_if_needed(
            self.work, self.state, self.journal, self.profile, usage,
            self._turns(6), "q", "next", True,
        )
        self.assertTrue(result["compacted"])
        self.assertEqual(result["level"] if "level" in result else "emergency", "emergency")

    def test_ok_and_warn_do_not_compact(self):
        for tokens in (1000, 4800):
            usage = UsageTracker()
            usage.add(tokens // 2, tokens // 2)
            result = compact_if_needed(
                self.work, self.state, self.journal, self.profile, usage,
                self._turns(6), "q", "next", True,
            )
            self.assertFalse(result["compacted"])

    def test_rebuild_messages_keeps_last_four_turns(self):
        turns = self._turns(6)
        messages = rebuild_messages("SYS", "CKPT", turns)
        self.assertEqual(len(messages), 6)
        self.assertEqual(messages[0], {"role": "system", "content": "SYS"})
        self.assertEqual(messages[1], {"role": "system", "content": "CKPT"})
        self.assertEqual([m["content"] for m in messages[2:]], ["turn 2", "turn 3", "turn 4", "turn 5"])

    def test_write_checkpoint_refuses_oversize(self):
        with self.assertRaises(ValueError):
            write_checkpoint(self.work, "x" * 2049, self.state)

    def test_system_prompt_within_limit(self):
        prompt = (Path(__file__).resolve().parent.parent / "prompts" / "system.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(prompt.encode("utf-8")), 4096)

    def test_context_module_imports_no_llm(self):
        src = (Path(__file__).resolve().parent.parent / "video_s" / "context.py").read_text(encoding="utf-8")
        self.assertNotIn("llm", src.lower())


if __name__ == "__main__":
    unittest.main()
