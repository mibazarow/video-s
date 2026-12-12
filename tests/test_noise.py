import array
import math
import random
import tempfile
import unittest
import wave
from pathlib import Path

from video_s.noise_plan import expand_cuts, marker_cuts
from video_s.tools.noise import detect_wav, gap_noise_cuts


def write_test_wav(path, rate=16000):
    samples = array.array("h")
    def silence(sec):
        samples.extend([0] * int(rate * sec))
    def tone(sec, freq=200, amp=0.15):
        for i in range(int(rate * sec)):
            samples.append(int(32767 * amp * math.sin(2 * math.pi * freq * i / rate)))
    def noise(sec, amp=0.5):
        rnd = random.Random(42)
        for _ in range(int(rate * sec)):
            samples.append(int(32767 * amp * (rnd.random() * 2 - 1)))
    silence(0.5)
    tone(1.0)
    noise(0.35)
    tone(1.0)
    silence(0.5)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


class TestCoughDetector(unittest.TestCase):
    def test_noise_burst_is_flagged(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "noise.wav"
            write_test_wav(path)
            result = detect_wav(path)
        candidates = result["candidates"]
        self.assertTrue(candidates, "expected a candidate")
        burst = [c for c in candidates if c["start"] >= 1.4 and c["end"] <= 2.1]
        self.assertTrue(burst, f"burst not found in {candidates}")
        self.assertGreaterEqual(burst[0]["score"], 0.72)
        self.assertTrue(any(1.4 <= a <= 1.7 and 1.5 <= b <= 2.1 for a, b in result["cuts"]))

    def test_pure_tone_is_not_cut(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tone.wav"
            samples = array.array("h")
            for i in range(16000 * 2):
                samples.append(int(32767 * 0.15 * math.sin(2 * math.pi * 200 * i / 16000)))
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(samples.tobytes())
            result = detect_wav(path)
        self.assertEqual(result["cuts"], [])


class TestMarkerCuts(unittest.TestCase):
    def test_only_bare_markers(self):
        segments = [
            {"start": 1, "end": 2, "text": "[кашель]"},
            {"start": 3, "end": 4, "text": "Кхм."},
            {"start": 5, "end": 6, "text": "мм"},
            {"start": 7, "end": 8, "text": "Вот [кашель] тут"},
        ]
        self.assertEqual(marker_cuts(segments), [(1.0, 2.0), (3.0, 4.0), (5.0, 6.0)])

    def test_expand_clamps(self):
        self.assertEqual(expand_cuts([(0.0, 1.0), (9.9, 10.0)], 10.0, margin=0.08),
                         [(0.0, 1.08), (9.82, 10.0)])


if __name__ == "__main__":
    unittest.main()


class TestGapNoise(unittest.TestCase):
    def test_noise_in_gap_is_cut(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "gap.wav"
            write_test_wav(path)
            segments = [{"start": 0.5, "end": 1.5}, {"start": 1.85, "end": 2.85}]
            cuts = gap_noise_cuts(path, segments)
        self.assertTrue(cuts)
        self.assertTrue(any(a <= 1.5 and b >= 1.85 for a, b in cuts))

    def test_tone_gap_is_not_cut(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "tone.wav"
            samples = array.array("h")
            for i in range(16000 * 3):
                amp = 0.15 if i < 16000 or i >= 32000 else 0.0
                samples.append(int(32767 * amp * math.sin(2 * math.pi * 200 * i / 16000)))
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(samples.tobytes())
            cuts = gap_noise_cuts(path, [{"start": 0, "end": 1}, {"start": 2, "end": 3}])
        self.assertEqual(cuts, [])
