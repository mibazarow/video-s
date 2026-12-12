import unittest

import numpy as np

from video_s.tools.band_scan import frame_rows, is_signature


class TestBandScan(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(1)
        self.base = self.rng.integers(0, 255, (180, 320), dtype=np.uint8)

    def test_band_signature(self):
        cur = self.base.copy()
        cur[80:91, :] = 0
        rows = frame_rows(self.base, cur)
        self.assertGreaterEqual(len(rows), 4)
        self.assertTrue(is_signature(rows))

    def test_thin_change_is_not_signature(self):
        cur = self.base.copy()
        cur[80:82, :] = 0
        self.assertFalse(is_signature(frame_rows(self.base, cur)))
