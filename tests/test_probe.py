import subprocess
import tempfile
import unittest
from pathlib import Path

from video_s.tools.probe import probe_source

FFMPEG = "/opt/homebrew/bin/ffmpeg"


class TestProbe(unittest.TestCase):
    def test_probe_color_mp4(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / "src.mp4"
            work = td / "work"
            subprocess.run(
                [FFMPEG, "-nostdin", "-y", "-f", "lavfi", "-i", "color=c=red:s=1280x720:d=2:r=30", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)],
                capture_output=True, text=True, timeout=60, check=True,
            )
            facts = probe_source(src, work)
            self.assertAlmostEqual(facts["fps"], 30.0, places=2)
            self.assertEqual(facts["width"], 1280)
            self.assertEqual(facts["height"], 720)
            self.assertGreaterEqual(facts["duration_s"], 1.9)
            self.assertLessEqual(facts["duration_s"], 2.2)
            self.assertFalse(facts["has_audio"])
            logs = list((work / "logs").glob("ffprobe-*.json"))
            self.assertEqual(len(logs), 1)


if __name__ == "__main__":
    unittest.main()
