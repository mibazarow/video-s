import unittest

from video_s.tools.ffmpeg_cut import select_filter


class TestConcatFilter(unittest.TestCase):
    def test_two_ranges(self):
        text = select_filter([(0, 60), (120, 180)], 60)
        self.assertIn("select='between(n,0,59)+between(n,120,179)'", text)
        self.assertIn("aselect='between(t,0.000000,0.999999)+between(t,2.000000,2.999999)'", text)
        self.assertIn("setpts=N/FRAME_RATE/TB[vout]", text)
