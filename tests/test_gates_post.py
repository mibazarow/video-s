import tempfile
import unittest
from pathlib import Path

from video_s.gates_post import (gate10_band, gate11_ssim, gate12_band, gate13_subtitles,
                                gate14_outputs, gate7_timeline, gate8_edges, gate9_duration,
                                sha256_file)


def make_srt(path, count=12):
    lines = []
    for i in range(count):
        lines += [str(i + 1), f"00:00:{i:02d},000 --> 00:00:{i + 1:02d},000", f"текст {i}", ""]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


class TestTimelineGates(unittest.TestCase):
    def test_gate7_contiguous(self):
        self.assertTrue(gate7_timeline([(0, 10), (10, 20)], 20)["ok"])
        self.assertFalse(gate7_timeline([(0, 10), (12, 20)], 20)["ok"])
        self.assertFalse(gate7_timeline([(0, 10), (9, 20)], 20)["ok"])
        self.assertFalse(gate7_timeline([], 0)["ok"])

    def test_gate8_edges(self):
        self.assertTrue(gate8_edges([(900, 1000)], 3000, 30)["ok"])
        self.assertFalse(gate8_edges([(899, 1000)], 3000, 30)["ok"])
        self.assertFalse(gate8_edges([(2000, 2101)], 3000, 30)["ok"])

    def test_gate9_duration(self):
        self.assertTrue(gate9_duration(100, 100)["ok"])
        self.assertFalse(gate9_duration(100, 102)["ok"])


class TestOutputGates(unittest.TestCase):
    def test_gate13_subtitles(self):
        with tempfile.TemporaryDirectory() as td:
            good = Path(td) / "good.srt"
            make_srt(good)
            self.assertTrue(gate13_subtitles(good)["ok"])
            empty = Path(td) / "empty.srt"
            empty.write_text("", encoding="utf-8")
            self.assertFalse(gate13_subtitles(empty)["ok"])

    def test_gate14_source_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "s.mp4"
            source.write_bytes(b"source")
            mp4 = Path(td) / "final.mp4"
            mp4.write_bytes(b"video")
            srt = Path(td) / "final.srt"
            srt.write_bytes(b"srt")
            before = sha256_file(source)
            self.assertTrue(gate14_outputs(mp4, srt, source, before)["ok"])
            source.write_bytes(b"changed")
            self.assertFalse(gate14_outputs(mp4, srt, source, before)["ok"])

    def test_band_and_ssim_wrappers(self):
        self.assertTrue(gate10_band({"ok": True})["ok"])
        self.assertTrue(gate11_ssim({"ok": True, "values": [0.99], "min": 0.99})["ok"])
        self.assertTrue(gate12_band({"ok": True})["ok"])
