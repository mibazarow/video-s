import unittest

from video_s.tools.ssim import parse_ssim


class TestSsimParse(unittest.TestCase):
    def test_parses_all(self):
        text = "[Parsed_ssim_0 @ 0x1] SSIM Y:0.997545 U:0.999 U:0.998 All:0.998156 (20.300000)\n"
        self.assertEqual(parse_ssim(text), [0.998156])
