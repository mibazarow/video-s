import array
import math
import tempfile
import unittest
import wave
from pathlib import Path

from video_s.tools.hallucinations import filter_segments


def write_wav(path):
    rate = 16000
    samples = array.array("h")
    for i in range(rate * 8):
        if i < rate * 5:
            samples.append(0)
        else:
            samples.append(int(32767 * 0.2 * math.sin(2 * math.pi * 200 * i / rate)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


class TestHallucinationFilter(unittest.TestCase):
    def test_drops_only_silent_segment_in_long_silence(self):
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "x.wav"
            write_wav(wav)
            segments = [
                {"id": 1, "start": 1.0, "end": 2.0, "text": "выдумка"},
                {"id": 2, "start": 4.2, "end": 6.0, "text": "живая речь"},
                {"id": 3, "start": 5.2, "end": 6.5, "text": "ещё речь"},
            ]
            kept, dropped = filter_segments(segments, wav, [(0.0, 5.0)])
        self.assertEqual([s["text"] for s in kept], ["живая речь", "ещё речь"])
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["text"], "выдумка")
        self.assertEqual([s["id"] for s in kept], [1, 2])

    def test_short_silence_is_not_a_hallucination(self):
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "x.wav"
            write_wav(wav)
            segments = [{"id": 1, "start": 1.0, "end": 2.0, "text": "x"}]
            kept, dropped = filter_segments(segments, wav, [(0.0, 3.0)])
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, [])
