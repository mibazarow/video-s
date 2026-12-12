import subprocess
import tempfile
import unittest
from pathlib import Path

from video_s.tools.ffmpeg_cut import (FFMPEG, MAX_SELECT_TERMS, render_h264,
                                      select_filter, split_ranges)


class TestConcatFilter(unittest.TestCase):
    def test_two_ranges(self):
        text = select_filter([(0, 60), (120, 180)], 60)
        self.assertIn("select='between(n,0,59)+between(n,120,179)'", text)
        self.assertIn("aselect='between(t,0.000000,0.999999)+between(t,2.000000,2.999999)'", text)
        self.assertIn("setpts=N/FRAME_RATE/TB[vout]", text)


class TestSplitRanges(unittest.TestCase):
    def test_splits_at_limit(self):
        chunks = split_ranges([(i, i + 1) for i in range(185)], limit=90)
        self.assertEqual([len(chunk) for chunk in chunks], [90, 90, 5])

    def test_default_limit_below_expression_cap(self):
        chunks = split_ranges([(i, i + 1) for i in range(200)])
        self.assertTrue(all(len(chunk) <= MAX_SELECT_TERMS for chunk in chunks))
        self.assertLess(MAX_SELECT_TERMS, 100)


class TestChunkedRender(unittest.TestCase):
    def test_more_than_100_ranges(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "src.mp4"
            subprocess.run(
                [FFMPEG, "-nostdin", "-y",
                 "-f", "lavfi", "-i", "testsrc2=s=160x120:d=12:r=30",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=12",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                 str(source)],
                check=True, capture_output=True,
            )
            kept = [(i * 3, i * 3 + 2) for i in range(120)]
            out = root / "out.mp4"
            result = render_h264(source, kept, out, 30, root / "filter.txt", root / "log.txt")
            self.assertEqual(result["parts"], 2)
            self.assertTrue(out.exists())
            probe = subprocess.run(
                ["/opt/homebrew/bin/ffprobe", "-v", "error", "-show_entries", "format=duration",
                 "-of", "csv=p=0", str(out)],
                check=True, capture_output=True, text=True,
            )
            self.assertAlmostEqual(float(probe.stdout.strip()), 8.0, delta=0.4)


if __name__ == "__main__":
    unittest.main()
