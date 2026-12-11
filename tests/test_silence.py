import unittest

from video_s.silence_plan import cuts_to_frames, merge_cuts, plan_pauses
from video_s.tools.silence import parse_silencedetect


class TestParseSilencedetect(unittest.TestCase):
    def test_pairs_and_trailing_start(self):
        text = (
            "silence_start: 1.0\n"
            "silence_end: 2.5 | silence_duration: 1.5\n"
            "silence_start: 9.0\n"
        )
        self.assertEqual(parse_silencedetect(text, duration_s=10.0), [(1.0, 2.5), (9.0, 10.0)])


def seg(i, start, end, text):
    return {"id": i, "start": start, "end": end, "text": text}


class TestPlanPauses(unittest.TestCase):
    def setUp(self):
        self.segments = [
            seg(1, 0, 2, "Привет."),
            seg(2, 4, 6, "Дальше идём."),
            seg(3, 8, 10, "и продолжаем,"),
            seg(4, 11, 13, "вот так."),
        ]

    def test_logical_after_sentence(self):
        cuts = plan_pauses([(2, 4)], self.segments, 20, block_starts=set())
        self.assertEqual(cuts, [(3.0, 4.0)])

    def test_default_inside_sentence(self):
        cuts = plan_pauses([(10, 11)], self.segments, 20, block_starts=set())
        self.assertEqual(cuts, [(10.3, 11.0)])

    def test_block_boundary_is_logical(self):
        cuts = plan_pauses([(2, 4)], self.segments, 20, block_starts={2})
        self.assertEqual(cuts, [(3.0, 4.0)])

    def test_short_gap_skipped(self):
        self.assertEqual(plan_pauses([(13, 13.4)], self.segments, 20, block_starts=set()), [])

    def test_long_gap_is_logical(self):
        cuts = plan_pauses([(13, 18)], self.segments, 20, block_starts=set())
        self.assertEqual(cuts, [(14.0, 18.0)])

    def test_straddled_silence_still_cut(self):
        self.assertEqual(plan_pauses([(1, 5)], self.segments, 20, block_starts=set()), [(1.3, 5.0)])

    def test_merge_and_frames(self):
        self.assertEqual(merge_cuts([(1, 2), (1.5, 3)]), [(1.0, 3.0)])
        self.assertEqual(cuts_to_frames([(1.0, 2.0)], 30), [(30, 60)])


if __name__ == "__main__":
    unittest.main()
