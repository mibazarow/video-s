import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from video_s.gates import gate6_plan_approved, hash_file
from video_s.planner import (
    PlannerError,
    content_map,
    extract_json,
    plan_cuts,
    plan_from_storyboard,
    resolve_asks,
    storyboard,
    write_plan_md,
    write_storyboard_md,
)


def make_segments(n=20, step=6.0, dur=5.0):
    return [
        {"id": i + 1, "start": i * step, "end": i * step + dur, "text": f"segment {i + 1} text"}
        for i in range(n)
    ]


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, messages, temperature=None, max_tokens=None):
        self.calls.append(messages)
        if not self.responses:
            raise AssertionError("no more canned responses")
        return SimpleNamespace(content=self.responses.pop(0))


def storyboard_json(verdict="cut", quote_first="segment 1 text", quote_last="segment 20 text", reason="оффтоп"):
    return json.dumps({"blocks": [{
        "from_seg": 1,
        "to_seg": 20,
        "verdict": verdict,
        "quote_first": quote_first,
        "quote_last": quote_last,
        "reason": reason,
    }]})


class TestExtractJson(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(extract_json('{"a": 1}'), {"a": 1})

    def test_fenced(self):
        self.assertEqual(extract_json('```json\n{"a": 1}\n```'), {"a": 1})

    def test_surrounding_text(self):
        self.assertEqual(extract_json('вот ответ: {"a": 1} конец'), {"a": 1})

    def test_garbage_raises(self):
        with self.assertRaises(PlannerError):
            extract_json("no json here")


class TestStoryboard(unittest.TestCase):
    def test_edge_blocks_forced_keep(self):
        segments = make_segments()
        llm = FakeLLM([storyboard_json(verdict="cut")])
        sb = storyboard(segments, llm, duration_s=120.0, fps=30.0)
        self.assertEqual(len(sb["blocks"]), 1)
        self.assertEqual(sb["blocks"][0]["verdict"], "keep")
        self.assertTrue(sb["blocks"][0]["forced_keep_edges"])
        self.assertEqual(sb["forced_edge_blocks"], 1)

    def test_invalid_verdict_raises_when_all_blocks_fail(self):
        segments = make_segments()
        llm = FakeLLM([storyboard_json(verdict="bogus"), storyboard_json(verdict="bogus")])
        with self.assertRaises(PlannerError):
            storyboard(segments, llm, duration_s=120.0, fps=30.0)
        self.assertEqual(len(llm.calls), 2)

    def test_quote_mismatch_raises_when_all_blocks_fail(self):
        segments = make_segments()
        llm = FakeLLM([storyboard_json(quote_first="nonexistent"), storyboard_json(quote_first="nonexistent")])
        with self.assertRaises(PlannerError):
            storyboard(segments, llm, duration_s=120.0, fps=30.0)
        self.assertEqual(len(llm.calls), 2)

    def test_gap_raises_when_all_blocks_fail(self):
        segments = make_segments()
        bad = json.dumps({"blocks": [
            {"from_seg": 1, "to_seg": 10, "verdict": "keep", "quote_first": "segment 1 text", "quote_last": "segment 10 text", "reason": "ok"},
            {"from_seg": 12, "to_seg": 20, "verdict": "keep", "quote_first": "segment 12 text", "quote_last": "segment 20 text", "reason": "ok"},
        ]})
        llm = FakeLLM([bad, bad])
        with self.assertRaises(PlannerError):
            storyboard(segments, llm, duration_s=120.0, fps=30.0)

    def test_partial_fallback_keeps_valid_blocks(self):
        segments = make_segments(40)
        valid = json.dumps({"blocks": [{
            "from_seg": 1, "to_seg": 30, "verdict": "keep",
            "quote_first": "segment 1 text", "quote_last": "segment 30 text",
            "reason": "ok",
        }]})
        llm = FakeLLM([valid, "garbage", "garbage"])
        sb = storyboard(segments, llm, duration_s=240.0, fps=30.0)
        self.assertEqual(len(sb["blocks"]), 2)
        self.assertEqual(sb["fallback_blocks"], 1)
        self.assertTrue(sb["blocks"][1].get("fallback_keep"))


class TestWriteStoryboardMd(unittest.TestCase):
    def test_writes_non_empty_with_counts(self):
        segments = make_segments()
        llm = FakeLLM([storyboard_json(verdict="cut")])
        sb = storyboard(segments, llm, duration_s=120.0, fps=30.0, source="test.mp4")
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "storyboard.md"
            write_storyboard_md(sb, path)
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.strip())
            self.assertIn("keep: 1", text)
            self.assertIn("cut: 0", text)
            self.assertIn("ask: 0", text)
            self.assertIn("test.mp4", text)
            self.assertIn("120.0s", text)


def plan_json(cuts):
    return json.dumps({"cuts": cuts})


def valid_cut():
    return {"from_frame": 900, "to_frame": 1200, "quote_first": "segment 6 text", "quote_last": "segment 7 text", "reason": "оффтоп"}


class TestPlanCuts(unittest.TestCase):
    def test_valid_cuts_pass(self):
        segments = make_segments()
        llm = FakeLLM([plan_json([valid_cut()])])
        plan = plan_cuts(segments, duration_s=120.0, fps=30.0, llm=llm)
        self.assertEqual(plan["cut_count"], 1)
        self.assertAlmostEqual(plan["removed_s"], 10.0, places=5)
        self.assertEqual(plan["cuts"][0]["from_frame"], 900)

    def test_cut_intersecting_first_30s_rejected(self):
        segments = make_segments()
        bad = valid_cut()
        bad["from_frame"] = 0
        bad["to_frame"] = 900
        llm = FakeLLM([plan_json([bad]), plan_json([bad])])
        with self.assertRaises(PlannerError):
            plan_cuts(segments, duration_s=120.0, fps=30.0, llm=llm)
        self.assertEqual(len(llm.calls), 2)

    def test_overlapping_cuts_rejected(self):
        segments = make_segments()
        c1 = valid_cut()
        c2 = valid_cut()
        c2["from_frame"] = 1100
        c2["to_frame"] = 1400
        c2["quote_first"] = "segment 7 text"
        c2["quote_last"] = "segment 8 text"
        llm = FakeLLM([plan_json([c1, c2]), plan_json([c1, c2])])
        with self.assertRaises(PlannerError):
            plan_cuts(segments, duration_s=120.0, fps=30.0, llm=llm)

    def test_quote_mismatch_rejected(self):
        segments = make_segments()
        bad = valid_cut()
        bad["quote_first"] = "nonexistent"
        llm = FakeLLM([plan_json([bad]), plan_json([bad])])
        with self.assertRaises(PlannerError):
            plan_cuts(segments, duration_s=120.0, fps=30.0, llm=llm)

    def test_zero_length_rejected(self):
        segments = make_segments()
        bad = valid_cut()
        bad["to_frame"] = bad["from_frame"]
        llm = FakeLLM([plan_json([bad]), plan_json([bad])])
        with self.assertRaises(PlannerError):
            plan_cuts(segments, duration_s=120.0, fps=30.0, llm=llm)

    def test_retry_once_then_error(self):
        segments = make_segments()
        llm = FakeLLM(["not json", "not json"])
        with self.assertRaises(PlannerError):
            plan_cuts(segments, duration_s=120.0, fps=30.0, llm=llm)
        self.assertEqual(len(llm.calls), 2)


def storyboard_with_cut(cut_blocks, keep_blocks=None):
    blocks = []
    for b in (keep_blocks or []):
        blocks.append(b)
    for b in cut_blocks:
        blocks.append(b)
    blocks.sort(key=lambda b: b["from_seg"])
    return {"source": "test.mp4", "duration_s": 120.0, "blocks": blocks, "forced_edge_blocks": 0}


def keep_block(from_seg, to_seg, reason="intro"):
    return {"from_seg": from_seg, "to_seg": to_seg, "verdict": "keep",
            "quote_first": f"segment {from_seg} text", "quote_last": f"segment {to_seg} text",
            "reason": reason, "start": (from_seg - 1) * 6.0, "end": (to_seg - 1) * 6.0 + 5.0}


def cut_block(from_seg, to_seg, reason="оффтоп"):
    return {"from_seg": from_seg, "to_seg": to_seg, "verdict": "cut",
            "quote_first": f"segment {from_seg} text", "quote_last": f"segment {to_seg} text",
            "reason": reason, "start": (from_seg - 1) * 6.0, "end": (to_seg - 1) * 6.0 + 5.0}


class TestPlanFromStoryboard(unittest.TestCase):
    def test_cut_block_one_cut(self):
        segments = make_segments(20, step=6.0, dur=5.0)
        sb = storyboard_with_cut([cut_block(6, 10)], [keep_block(1, 5), keep_block(11, 20)])
        plan = plan_from_storyboard(sb, segments, duration_s=120.0, fps=30.0)
        self.assertEqual(plan["cut_count"], 1)
        cut = plan["cuts"][0]
        self.assertEqual(cut["from_frame"], round(30.0 * 30.0))
        self.assertEqual(cut["to_frame"], round(59.0 * 30.0))
        self.assertEqual(cut["quote_first"], "segment 6 text")
        self.assertEqual(cut["quote_last"], "segment 10 text")
        self.assertEqual(cut["reason"], "оффтоп")
        self.assertAlmostEqual(plan["removed_s"], (1770 - 900) / 30.0, places=5)

    def test_adjacent_cut_blocks_merge(self):
        segments = make_segments(20, step=6.0, dur=5.0)
        sb = storyboard_with_cut([cut_block(6, 8, "оффтоп"), cut_block(9, 10, "пауза")],
                                [keep_block(1, 5), keep_block(11, 20)])
        plan = plan_from_storyboard(sb, segments, duration_s=120.0, fps=30.0)
        self.assertEqual(plan["cut_count"], 1)
        cut = plan["cuts"][0]
        self.assertEqual(cut["from_frame"], round(30.0 * 30.0))
        self.assertEqual(cut["to_frame"], round(59.0 * 30.0))
        self.assertEqual(cut["quote_first"], "segment 6 text")
        self.assertEqual(cut["quote_last"], "segment 10 text")
        self.assertEqual(cut["reason"], "оффтоп; пауза")

    def test_non_adjacent_cut_blocks_stay_separate(self):
        segments = make_segments(20, step=6.0, dur=5.0)
        sb = storyboard_with_cut([cut_block(6, 7, "оффтоп"), cut_block(9, 10, "пауза")],
                                [keep_block(1, 5), keep_block(8, 8), keep_block(11, 20)])
        plan = plan_from_storyboard(sb, segments, duration_s=120.0, fps=30.0)
        self.assertEqual(plan["cut_count"], 2)
        self.assertEqual(plan["cuts"][0]["from_frame"], round(30.0 * 30.0))
        self.assertEqual(plan["cuts"][0]["to_frame"], round(41.0 * 30.0))
        self.assertEqual(plan["cuts"][1]["from_frame"], round(48.0 * 30.0))
        self.assertEqual(plan["cuts"][1]["to_frame"], round(59.0 * 30.0))

    def test_fractional_segment_does_not_spill_into_next(self):
        segments = make_segments(20, step=6.0, dur=5.0)
        segments[5]["start"] = 30.04
        segments[5]["end"] = 31.74
        segments[6]["start"] = 31.74
        sb = storyboard_with_cut([{
            "from_seg": 6, "to_seg": 6, "verdict": "cut",
            "quote_first": "segment 6 text", "quote_last": "segment 6 text",
            "reason": "оффтоп", "start": 30.04, "end": 31.74,
        }], [keep_block(1, 5), keep_block(7, 20)])
        plan = plan_from_storyboard(sb, segments, duration_s=120.0, fps=30.0)
        self.assertEqual(plan["cut_count"], 1)
        cut = plan["cuts"][0]
        self.assertEqual(cut["from_frame"], 902)
        self.assertEqual(cut["to_frame"], 952)
        self.assertEqual(cut["quote_last"], "segment 6 text")

    def test_no_cut_blocks_raises(self):
        segments = make_segments(20, step=6.0, dur=5.0)
        sb = storyboard_with_cut([], [keep_block(1, 20)])
        with self.assertRaises(PlannerError) as ctx:
            plan_from_storyboard(sb, segments, duration_s=120.0, fps=30.0)
        self.assertIn("нет блоков", str(ctx.exception))

    def test_plan_passes_gate6_with_hash(self):
        segments = make_segments(20, step=6.0, dur=5.0)
        sb = storyboard_with_cut([cut_block(6, 10)], [keep_block(1, 5), keep_block(11, 20)])
        plan = plan_from_storyboard(sb, segments, duration_s=120.0, fps=30.0)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "plan.md"
            write_plan_md(plan, "test.mp4", 120.0, 30.0, path)
            text = path.read_text(encoding="utf-8")
            self.assertIn("quote_first=", text)
            self.assertIn("quote_last=", text)
            r = gate6_plan_approved(path, hash_file(path))
            self.assertTrue(r.ok, r.reason)


class TestWritePlanMd(unittest.TestCase):
    def test_gate6_passes_with_hash(self):
        segments = make_segments()
        llm = FakeLLM([plan_json([valid_cut()])])
        plan = plan_cuts(segments, duration_s=120.0, fps=30.0, llm=llm)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "plan.md"
            write_plan_md(plan, "test.mp4", 120.0, 30.0, path)
            text = path.read_text(encoding="utf-8")
            self.assertIn("quote_first=", text)
            self.assertIn("quote_last=", text)
            self.assertIn("00:00:30.000", text)
            r = gate6_plan_approved(path, hash_file(path))
            self.assertTrue(r.ok, r.reason)


if __name__ == "__main__":
    unittest.main()


class TestContentMap(unittest.TestCase):
    def test_valid_map(self):
        segments = make_segments(20)
        payload = json.dumps({"chapters": [{
            "from_seg": 1, "to_seg": 20, "title": "Настройка",
            "summary": "Провайдер и модель", "key_points": ["API", "контекст"],
        }]})
        cm = content_map(segments, FakeLLM([payload]))
        self.assertEqual(len(cm["chapters"]), 1)
        self.assertEqual(cm["chapters"][0]["title"], "Настройка")

    def test_invalid_map_is_empty_after_retry(self):
        segments = make_segments(20)
        cm = content_map(segments, FakeLLM(["no", "still no"]))
        self.assertEqual(cm["chapters"], [])
        self.assertIn("error", cm)

    def test_resolve_ask_to_cut(self):
        segments = make_segments(20)
        blocks = [{"from_seg": 1, "to_seg": 20, "verdict": "ask", "reason": "?"}]
        llm = FakeLLM([json.dumps({"verdict": "cut", "reason": "дубль"})])
        out = resolve_asks(blocks, segments, llm, {"chapters": []})
        self.assertEqual(out[0]["verdict"], "cut")
        self.assertTrue(out[0]["ask_resolved"])

    def test_storyboard_md_shows_map(self):
        sb = {
            "source": "x", "duration_s": 120, "blocks": [],
            "forced_edge_blocks": 0, "vision": {"enabled": False},
            "content_map": {"chapters": [{
                "from_seg": 1, "to_seg": 20, "title": "Настройка",
                "summary": "Провайдер", "key_points": [],
            }]},
        }
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "s.md"
            write_storyboard_md(sb, path)
            text = path.read_text(encoding="utf-8")
        self.assertIn("## Карта содержания", text)
        self.assertIn("Настройка", text)


class TestBrief(unittest.TestCase):
    def test_brief_reaches_storyboard_prompt(self):
        segments = make_segments()
        llm = FakeLLM([storyboard_json()])
        storyboard(segments, llm, duration_s=120.0, fps=30.0,
                   brief="оставить сцену с откатом, убрать хостинг")
        joined = json.dumps(llm.calls, ensure_ascii=False)
        self.assertIn("оставить сцену с откатом", joined)

    def test_brief_reaches_resolve_ask_prompt(self):
        segments = make_segments()
        blocks = [{"from_seg": 1, "to_seg": 20, "verdict": "ask", "reason": "?"}]
        llm = FakeLLM([json.dumps({"verdict": "keep", "reason": "нужно"})])
        resolve_asks(blocks, segments, llm, {"chapters": []}, brief="не резать пример")
        joined = json.dumps(llm.calls, ensure_ascii=False)
        self.assertIn("не резать пример", joined)
