import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

from video_s.tools import TOOLS, VISION_TOOLS
from video_s.tools.transcribe import _collapse_ladders, _run
from video_s.tools.transcript_io import read_transcript

ROOT = Path(__file__).resolve().parent.parent
VIDEO_S = ROOT / "video_s"


def make_source_json(work_dir, n=50):
    transcript = Path(work_dir) / "transcript"
    transcript.mkdir(parents=True, exist_ok=True)
    segments = [
        {"id": i, "start": float(i * 2), "end": float(i * 2 + 1.5), "text": f"segment {i}"}
        for i in range(1, n + 1)
    ]
    (transcript / "source.json").write_text(
        json.dumps({"source": "x.mp4", "language": "ru", "vad": "skipped(no-model)", "model": "ggml-large-v3", "segments": segments}),
        encoding="utf-8",
    )


class TestRegistry(unittest.TestCase):
    def test_core_registry_exact(self):
        self.assertEqual(set(TOOLS), {"probe_source", "transcribe", "read_transcript"})

    def test_vision_registry_exact(self):
        self.assertEqual(set(VISION_TOOLS), {"grab_frames", "vision_check"})


class TestReadTranscript(unittest.TestCase):
    def test_accepts_1_to_40(self):
        with tempfile.TemporaryDirectory() as td:
            make_source_json(td, 50)
            for n in (1, 40):
                segs = read_transcript(td, 1, n)
                self.assertEqual(len(segs), n)

    def test_refuses_41(self):
        with tempfile.TemporaryDirectory() as td:
            make_source_json(td, 50)
            with self.assertRaises(ValueError):
                read_transcript(td, 1, 41)

    def test_returns_right_slice(self):
        with tempfile.TemporaryDirectory() as td:
            make_source_json(td, 50)
            segs = read_transcript(td, 10, 15)
            self.assertEqual([s["id"] for s in segs], [10, 11, 12, 13, 14, 15])
            self.assertEqual(segs[0]["text"], "segment 10")

    def test_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                read_transcript(td, 1, 5)

    def test_invalid_range_raises(self):
        with tempfile.TemporaryDirectory() as td:
            make_source_json(td, 50)
            with self.assertRaises(ValueError):
                read_transcript(td, 0, 5)
            with self.assertRaises(ValueError):
                read_transcript(td, 10, 5)


class TestCollapseLadders(unittest.TestCase):
    def test_collapses_more_than_five_identical(self):
        segs = [{"id": i + 1, "start": float(i), "end": float(i + 1), "text": "same"} for i in range(7)]
        out, removed = _collapse_ladders(segs)
        self.assertEqual(len(out), 1)
        self.assertEqual(removed, 6)

    def test_keeps_five_identical(self):
        segs = [{"id": i + 1, "start": float(i), "end": float(i + 1), "text": "same"} for i in range(5)]
        out, removed = _collapse_ladders(segs)
        self.assertEqual(len(out), 5)
        self.assertEqual(removed, 0)

    def test_alternating_untouched(self):
        segs = [{"id": i + 1, "start": float(i), "end": float(i + 1), "text": "a" if i % 2 else "b"} for i in range(8)]
        out, removed = _collapse_ladders(segs)
        self.assertEqual(len(out), 8)
        self.assertEqual(removed, 0)
        self.assertEqual([s["id"] for s in out], list(range(1, 9)))


class TestRunDecoding(unittest.TestCase):
    def test_utf8_stderr_does_not_crash(self):
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "stderr.log"
            _run([sys.executable, "-c", "import sys; sys.stderr.write('привет')"], 10, log)
            self.assertIn("привет", log.read_text(encoding="utf-8"))


class TestASTScan(unittest.TestCase):
    def test_subprocess_only_under_tools(self):
        for p in VIDEO_S.rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name.split(".")[0] == "subprocess":
                            self.assertIn("tools", p.relative_to(VIDEO_S).parts, f"{p}: subprocess outside video_s/tools/")
                elif isinstance(node, ast.ImportFrom):
                    if (node.module or "").split(".")[0] == "subprocess":
                        self.assertIn("tools", p.relative_to(VIDEO_S).parts, f"{p}: subprocess outside video_s/tools/")

    def test_no_shell_true(self):
        for p in VIDEO_S.rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            self.fail(f"{p}: shell=True forbidden")

    def test_no_forbidden_imports_or_calls(self):
        forbidden_imports = {"requests", "sqlite3", "platform"}
        for p in VIDEO_S.rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        self.assertNotIn(a.name.split(".")[0], forbidden_imports, f"{p}: forbidden import {a.name}")
                elif isinstance(node, ast.ImportFrom):
                    self.assertNotIn((node.module or "").split(".")[0], forbidden_imports, f"{p}: forbidden import {node.module}")
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                    if node.value.id == "os" and node.attr == "system":
                        self.fail(f"{p}: os.system forbidden")


if __name__ == "__main__":
    unittest.main()
