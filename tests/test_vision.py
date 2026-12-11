import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from video_s.llm import qwen4_config
from video_s.planner import plan_from_storyboard, storyboard, write_plan_md
from video_s.tools.frames import grab_frames
from video_s.tools.vision import vision_check
from video_s.vision import VisionSensor

FFMPEG = "/opt/homebrew/bin/ffmpeg"
FFPROBE = "/opt/homebrew/bin/ffprobe"


def make_mp4(path, duration=2, size="1280x720"):
    subprocess.run(
        [FFMPEG, "-nostdin", "-y", "-f", "lavfi",
         "-i", f"color=c=red:s={size}:d={duration}:r=30",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        capture_output=True, text=True, timeout=60, check=True,
    )


def make_jpeg(path):
    subprocess.run(
        [FFMPEG, "-nostdin", "-y", "-f", "lavfi", "-i", "color=c=red:s=64x64",
         "-frames:v", "1", str(path)],
        capture_output=True, text=True, timeout=30, check=True,
    )


def jpeg_size(path):
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=30, check=True,
    ).stdout.strip()
    w, h = out.split(",")[:2]
    return int(w), int(h)


def make_segments(n=20, step=6.0, dur=5.0):
    return [
        {"id": i + 1, "start": i * step, "end": i * step + dur, "text": f"segment {i + 1} text"}
        for i in range(n)
    ]


class FakeVisionLLM:
    def __init__(self, content, vision=True):
        self.config = SimpleNamespace(vision=vision)
        self.content = content
        self.calls = 0

    def chat(self, messages, temperature=None, max_tokens=None):
        self.calls += 1
        return SimpleNamespace(content=self.content, model="fake-vlm")


class FakeSensor:
    def __init__(self, segments):
        self.segments = segments
        self.calls = 0

    def describe_segments(self, segments, duration_s):
        self.calls += 1
        return {"enabled": True, "segments": self.segments, "frames": len(self.segments),
                "silent": False, "errors": [], "model": "fake-vlm"}


def vision_json(entries):
    return json.dumps({"frames": entries})


class TestQwen4Config(unittest.TestCase):
    def test_local_qwen4_defaults(self):
        cfg = qwen4_config("http://127.0.0.1:1/v1", "Qwen4-35B-A3B", vision=True)
        self.assertEqual(cfg.model, "Qwen4-35B-A3B")
        self.assertTrue(cfg.vision)
        self.assertEqual(cfg.chat_template_kwargs, {"enable_thinking": False, "reasoning_effort": "off"})


class TestGrabFrames(unittest.TestCase):
    def test_extracts_requested_frames_and_caps_size(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.mp4"
            make_mp4(src)
            frames = grab_frames(src, td, [0.2, 1.0, 1.8], duration_s=2.0)
            self.assertEqual(len(frames), 3)
            for f in frames:
                self.assertTrue(Path(f["path"]).exists())
                self.assertLess(f["bytes"], 200 * 1024)
                w, h = jpeg_size(f["path"])
                self.assertLessEqual(max(w, h), 1024)

    def test_rejects_bad_times(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "src.mp4"
            make_mp4(src)
            for bad in ([], [-1.0], [2.0], [3.0], list(range(61))):
                with self.assertRaises(ValueError):
                    grab_frames(src, td, bad, duration_s=2.0)


class TestVisionCheck(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.dir = Path(self.td.name)
        self.jpg = self.dir / "f.jpg"
        make_jpeg(self.jpg)
        self.frames = [{"t": t, "path": str(self.jpg)} for t in (0.2, 1.0, 1.8)]

    def tearDown(self):
        self.td.cleanup()

    def test_valid_json(self):
        content = vision_json([
            {"t": 0.2, "kind": "screen", "quality": "ok", "note": "слайд"},
            {"t": 1.0, "kind": "face", "quality": "ok", "note": "говорит"},
            {"t": 1.8, "kind": "other", "quality": "blur", "note": "переход"},
        ])
        llm = FakeVisionLLM(content)
        r = vision_check(self.frames, "что в кадре?", llm)
        self.assertEqual(len(r["frames"]), 3)
        self.assertFalse(r["silent"])
        self.assertEqual(r["model"], "fake-vlm")

    def test_invalid_json_is_silent(self):
        llm = FakeVisionLLM("не json")
        r = vision_check(self.frames, "что в кадре?", llm)
        self.assertEqual(r["frames"], [])
        self.assertTrue(r["silent"])
        self.assertTrue(r["errors"])

    def test_invented_time_is_dropped(self):
        llm = FakeVisionLLM(vision_json([
            {"t": 99.0, "kind": "screen", "quality": "ok", "note": "выдумка"},
        ]))
        r = vision_check(self.frames, "что в кадре?", llm)
        self.assertEqual(r["frames"], [])
        self.assertTrue(r["silent"])

    def test_long_note_truncated(self):
        words = " ".join(f"w{i}" for i in range(15))
        llm = FakeVisionLLM(vision_json([
            {"t": 1.0, "kind": "face", "quality": "ok", "note": words},
        ]))
        r = vision_check(self.frames, "что в кадре?", llm)
        self.assertEqual(len(r["frames"]), 1)
        self.assertEqual(len(r["frames"][0]["note"].split()), 12)
        self.assertTrue(r["frames"][0]["note_truncated"])

    def test_bad_enum_dropped(self):
        llm = FakeVisionLLM(vision_json([
            {"t": 1.0, "kind": "spaceship", "quality": "ok", "note": "x"},
        ]))
        r = vision_check(self.frames, "что в кадре?", llm)
        self.assertEqual(r["frames"], [])
        self.assertTrue(r["silent"])

    def test_vision_disabled_does_not_call_model(self):
        llm = FakeVisionLLM("{}", vision=False)
        r = vision_check(self.frames, "что в кадре?", llm)
        self.assertTrue(r["silent"])
        self.assertIn("vision disabled", r["errors"])
        self.assertEqual(llm.calls, 0)


class TestVisionSensor(unittest.TestCase):
    def test_maps_frames_to_segments(self):
        segments = make_segments(2, step=4.0, dur=2.0)  # midpoints 1.0 and 5.0
        sensor = VisionSensor("/tmp/x.mp4", "/tmp/w", SimpleNamespace(config=SimpleNamespace(vision=True)))
        frames = [{"t": 1.0, "path": "a"}, {"t": 5.0, "path": "b"}]
        result = {"frames": [
            {"t": 1.0, "kind": "screen", "quality": "ok", "note": "слайд"},
            {"t": 5.0, "kind": "face", "quality": "ok", "note": "лицо"},
        ], "silent": False, "errors": [], "model": "fake"}
        with mock.patch("video_s.vision.grab_frames", return_value=frames), \
             mock.patch("video_s.vision.vision_check", return_value=result):
            r = sensor.describe_segments(segments, duration_s=10.0)
        self.assertTrue(r["enabled"])
        self.assertEqual(set(r["segments"]), {1, 2})
        self.assertEqual(r["segments"][1]["kind"], "screen")
        self.assertEqual(r["segments"][2]["kind"], "face")

    def test_unavailable_is_off(self):
        sensor = VisionSensor("/tmp/x.mp4", "/tmp/w", SimpleNamespace(config=SimpleNamespace(vision=False)))
        r = sensor.describe_segments(make_segments(2), 10.0)
        self.assertFalse(r["enabled"])
        self.assertEqual(r["segments"], {})


class TestVisionPlanEquivalence(unittest.TestCase):
    def _storyboard(self, with_visual):
        block = {
            "from_seg": 6, "to_seg": 10, "verdict": "cut",
            "quote_first": "segment 6 text", "quote_last": "segment 10 text",
            "reason": "оффтоп", "start": 30.0, "end": 59.0,
        }
        if with_visual:
            block["visual"] = [{"seg": 6, "t": 31.0, "kind": "screen", "quality": "ok", "note": "слайд"}]
        return {"source": "x.mp4", "duration_s": 120.0, "blocks": [block], "forced_edge_blocks": 0}

    def test_plan_md_identical_with_and_without_visual(self):
        segments = make_segments(20)
        plain = plan_from_storyboard(self._storyboard(False), segments, 120.0, 30.0)
        visual = plan_from_storyboard(self._storyboard(True), segments, 120.0, 30.0)
        self.assertEqual(plain, visual)
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "plain.md"
            p2 = Path(td) / "visual.md"
            write_plan_md(plain, "x.mp4", 120.0, 30.0, p1)
            write_plan_md(visual, "x.mp4", 120.0, 30.0, p2)
            self.assertEqual(p1.read_bytes(), p2.read_bytes())


class TestStoryboardVision(unittest.TestCase):
    def test_visual_attached_and_plan_unchanged(self):
        segments = make_segments(20)
        sb_json = json.dumps({"blocks": [{
            "from_seg": 1, "to_seg": 20, "verdict": "cut",
            "quote_first": "segment 1 text", "quote_last": "segment 20 text",
            "reason": "оффтоп",
        }]})
        llm = FakeVisionLLM(sb_json)
        sensor = FakeSensor({1: {"t": 2.5, "kind": "screen", "quality": "ok", "note": "слайд"}})
        sb = storyboard(segments, llm, duration_s=120.0, fps=30.0, vision_sensor=sensor)
        self.assertTrue(sb["vision"]["enabled"])
        self.assertEqual(len(sb["blocks"]), 1)
        self.assertTrue(sb["blocks"][0]["visual"])
        self.assertTrue(sb["blocks"][0]["forced_keep_edges"])

        sb_off = storyboard(segments, FakeVisionLLM(sb_json), duration_s=120.0, fps=30.0)
        self.assertFalse(sb_off["vision"]["enabled"])
        self.assertEqual(sb_off["blocks"][0]["visual"], [])
        self.assertEqual(sb["blocks"][0]["from_seg"], sb_off["blocks"][0]["from_seg"])


if __name__ == "__main__":
    unittest.main()
