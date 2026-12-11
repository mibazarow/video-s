import tempfile
import unittest
from pathlib import Path

from video_s.gates import (
    GateResult,
    gate1_one_source,
    gate2_resolve_ready,
    gate3_fps_before_timeline,
    gate4_transcript_sane,
    gate5_storyboard_shown,
    gate6_plan_approved,
    hash_file,
)


def make_srt(path, texts):
    def fmt(t):
        h = t // 3600
        m = (t % 3600) // 60
        s = t % 60
        return f"{h:02d}:{m:02d}:{s:02d},000"
    lines = []
    for i, text in enumerate(texts):
        start = i * 4
        end = start + 3
        lines.append(f"{i + 1}")
        lines.append(f"{fmt(start)} --> {fmt(end)}")
        lines.append(text)
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


class TestGate1(unittest.TestCase):
    def test_pass(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "15.mp4").write_bytes(b"x")
            r = gate1_one_source(d)
            self.assertTrue(r.ok)

    def test_two_mp4_fails(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "a.mp4").write_bytes(b"x")
            (d / "b.mp4").write_bytes(b"x")
            r = gate1_one_source(d)
            self.assertFalse(r.ok)

    def test_ds_store_is_ignored(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "15.mp4").write_bytes(b"x")
            out = d / "OUT"
            out.mkdir()
            (out / ".DS_Store").write_bytes(b"x")
            work = d / "work"
            work.mkdir()
            (work / ".DS_Store").write_bytes(b"x")
            r = gate1_one_source(d)
            self.assertTrue(r.ok)

    def test_out_not_clean_fails(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "15.mp4").write_bytes(b"x")
            out = d / "OUT"
            out.mkdir()
            (out / "15-final.mp4").write_bytes(b"x")
            r = gate1_one_source(d)
            self.assertFalse(r.ok)
            self.assertEqual(r.reason, "OUT not clean")

    def test_leftover_work_different_source_fails(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "15.mp4").write_bytes(b"x")
            (d / "work" / "other").mkdir(parents=True)
            r = gate1_one_source(d)
            self.assertFalse(r.ok)


class TestGate2(unittest.TestCase):
    def test_pass(self):
        r = gate2_resolve_ready(Path("/tmp/x.mp4"), 30.0, lambda s, f: (True, "ok"))
        self.assertTrue(r.ok)

    def test_fail(self):
        r = gate2_resolve_ready(Path("/tmp/x.mp4"), 30.0, lambda s, f: (False, "Resolve not running"))
        self.assertFalse(r.ok)
        self.assertEqual(r.reason, "Resolve not running")

    def test_probe_exception_fails_closed(self):
        def boom(s, f):
            raise RuntimeError("boom")
        r = gate2_resolve_ready(Path("/tmp/x.mp4"), 30.0, boom)
        self.assertFalse(r.ok)
        self.assertIn("RuntimeError", r.reason)


class TestGate3(unittest.TestCase):
    def test_pass(self):
        r = gate3_fps_before_timeline(30.0, 30.0)
        self.assertTrue(r.ok)

    def test_fps_mismatch_fails(self):
        r = gate3_fps_before_timeline(24.0, 29.97)
        self.assertFalse(r.ok)

    def test_zero_fps_fails(self):
        r = gate3_fps_before_timeline(0.0, 30.0)
        self.assertFalse(r.ok)

    def test_none_fps_fails(self):
        r = gate3_fps_before_timeline(None, 30.0)
        self.assertFalse(r.ok)


class TestGate4(unittest.TestCase):
    def test_pass(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "source.srt"
            make_srt(p, [f"segment {i}" for i in range(15)])
            r = gate4_transcript_sane(p)
            self.assertTrue(r.ok)
            self.assertEqual(r.data["segments"], 15)

    def test_too_few_segments_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "source.srt"
            make_srt(p, [f"segment {i}" for i in range(5)])
            r = gate4_transcript_sane(p)
            self.assertFalse(r.ok)

    def test_ladder_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "source.srt"
            texts = [f"unique {i}" for i in range(5)] + ["same text"] * 6 + [f"unique {i}" for i in range(5, 10)]
            make_srt(p, texts)
            r = gate4_transcript_sane(p)
            self.assertFalse(r.ok)

    def test_empty_segment_text_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "source.srt"
            lines = []
            for i in range(13):
                start = i * 4
                end = start + 3
                lines.append(str(i + 1))
                lines.append(f"00:00:{start:02d},000 --> 00:00:{end:02d},000")
                if i != 5:
                    lines.append(f"segment {i}")
                lines.append("")
            p.write_text("\n".join(lines), encoding="utf-8")
            r = gate4_transcript_sane(p)
            self.assertFalse(r.ok)
            self.assertEqual(r.reason, "empty segment text")
            self.assertEqual(r.data["id"], 6)

    def test_empty_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "source.srt"
            p.write_text("", encoding="utf-8")
            r = gate4_transcript_sane(p)
            self.assertFalse(r.ok)


class TestGate5(unittest.TestCase):
    def test_pass(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "storyboard.md"
            p.write_text("storyboard", encoding="utf-8")
            r = gate5_storyboard_shown(p, hash_file(p))
            self.assertTrue(r.ok)

    def test_hash_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "storyboard.md"
            p.write_text("storyboard", encoding="utf-8")
            r = gate5_storyboard_shown(p, "0" * 64)
            self.assertFalse(r.ok)

    def test_missing_fails(self):
        r = gate5_storyboard_shown(Path("/tmp/nonexistent-storyboard.md"), "0" * 64)
        self.assertFalse(r.ok)


class TestGate6(unittest.TestCase):
    def test_pass(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.md"
            p.write_text('# План\n- 00:12:03–00:13:47 — оффтоп quote_first="слушай" quote_last="вот так"\n', encoding="utf-8")
            r = gate6_plan_approved(p, hash_file(p))
            self.assertTrue(r.ok)

    def test_no_quote_markers_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.md"
            p.write_text("# План\n- 00:12:03–00:13:47 — оффтоп\n", encoding="utf-8")
            r = gate6_plan_approved(p, hash_file(p))
            self.assertFalse(r.ok)

    def test_hash_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.md"
            p.write_text('- 00:12:03–00:13:47 — оффтоп quote_first="a" quote_last="b"\n', encoding="utf-8")
            r = gate6_plan_approved(p, "0" * 64)
            self.assertFalse(r.ok)


if __name__ == "__main__":
    unittest.main()
