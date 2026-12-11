import tempfile
import unittest
from pathlib import Path

from video_s.postprod import build_kept_ranges, parse_plan_frames


class TestParsePlan(unittest.TestCase):
    def test_reads_two_cuts(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.md"
            p.write_text(
                "00:00:01.000–00:00:02.000  frames=60-120  quote_first=\"a\" quote_last=\"b\"\n"
                "00:00:03.000–00:00:04.000  frames=180-240  quote_first=\"c\" quote_last=\"d\"\n",
                encoding="utf-8",
            )
            self.assertEqual(parse_plan_frames(p), [(60, 120), (180, 240)])

    def test_no_cuts_raises(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.md"
            p.write_text("# plan\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_plan_frames(p)

    def test_overlap_raises(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "plan.md"
            p.write_text("frames=60-200\nframes=150-260\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                parse_plan_frames(p)


class TestKeptRanges(unittest.TestCase):
    def test_offset_inward(self):
        self.assertEqual(
            build_kept_ranges([(100, 200), (500, 600)], 1000, offset=3),
            [(0, 103), (197, 503), (597, 1000)],
        )

    def test_trailing_range_after_cut_near_end(self):
        self.assertEqual(build_kept_ranges([(900, 1000)], 1000, offset=3), [(0, 903), (997, 1000)])

    def test_short_cut_raises(self):
        with self.assertRaises(ValueError):
            build_kept_ranges([(100, 105)], 1000, offset=3)

    def test_cut_beyond_source_raises(self):
        with self.assertRaises(ValueError):
            build_kept_ranges([(900, 1100)], 1000, offset=3)

    def test_zero_offset_keeps_everything_around_cuts(self):
        self.assertEqual(
            build_kept_ranges([(100, 200)], 300, offset=0),
            [(0, 100), (200, 300)],
        )


if __name__ == "__main__":
    unittest.main()
