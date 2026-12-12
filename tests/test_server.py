import tempfile
import time
import unittest
from pathlib import Path

from video_s.config import Config
from video_s.pipeline import PipelineAborted
from video_s.server import ServerApp


def fake_run(source, answers, brief=""):
    answers("Оставить транскрипт?")
    return {"postprod": {"final": {"path": "/tmp/final.mp4"}}}


class TestServerApp(unittest.TestCase):
    def test_sources_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "b.mp4").write_bytes(b"x")
            (root / "a.mp4").write_bytes(b"x")
            (root / ".DS_Store").write_bytes(b"x")
            app = ServerApp(config=Config(root=root), run_job=fake_run)
            self.assertEqual(app.sources(), ["a.mp4", "b.mp4"])
            status = app.status()
            self.assertFalse(status["running"])
            self.assertEqual(status["out"], str(root / "OUT"))

    def test_question_answer_and_done(self):
        with tempfile.TemporaryDirectory() as td:
            app = ServerApp(config=Config(root=Path(td)), run_job=fake_run)
            app.start("a.mp4")
            last_id = 0
            seen_question = False
            deadline = time.time() + 5
            while time.time() < deadline:
                events = app.bus.wait(last_id, timeout=0.2)
                for idx, event in events:
                    last_id = idx
                    if event["type"] == "question":
                        seen_question = True
                        app.answer("да")
                    if event["type"] == "done":
                        self.assertEqual(event["final"], "/tmp/final.mp4")
                        self.assertFalse(app.running)
                        return
            self.fail(f"no done event (question={seen_question})")


if __name__ == "__main__":
    unittest.main()


class TestBrief(unittest.TestCase):
    def test_brief_reaches_runner_and_status(self):
        with tempfile.TemporaryDirectory() as td:
            received = []
            def fake(source, answers, brief=""):
                received.append(brief)
                return {"postprod": {"final": {"path": "/tmp/final.mp4"}}}

            app = ServerApp(config=Config(root=Path(td)), run_job=fake)
            app.start("a.mp4", "оставить откаты")
            deadline = time.time() + 5
            while time.time() < deadline and app.running:
                time.sleep(0.05)
            self.assertEqual(received, ["оставить откаты"])
            self.assertEqual(app.status()["brief"], "оставить откаты")


class TestAnswers(unittest.TestCase):
    def test_free_text_reaches_runner(self):
        with tempfile.TemporaryDirectory() as td:
            received = []

            def fake(source, answers, brief=""):
                received.append(answers("Что поправить?"))
                return {"postprod": {"final": {"path": "/tmp/final.mp4"}}}

            app = ServerApp(config=Config(root=Path(td)), run_job=fake)
            app.start("a.mp4")
            last_id = 0
            answered = False
            deadline = time.time() + 5
            while time.time() < deadline:
                events = app.bus.wait(last_id, timeout=0.1)
                for idx, event in events:
                    last_id = idx
                    if event["type"] == "question" and not answered:
                        app.answer("убери блок про хостинг")
                        answered = True
                    if event["type"] == "done":
                        self.assertEqual(received, ["убери блок про хостинг"])
                        return
            self.fail("no done event")

    def test_aborted_event(self):
        def fake(source, answers, brief=""):
            raise PipelineAborted("раскадровка не принята: нет")

        with tempfile.TemporaryDirectory() as td:
            app = ServerApp(config=Config(root=Path(td)), run_job=fake)
            app.start("a.mp4")
            last_id = 0
            deadline = time.time() + 5
            while time.time() < deadline:
                events = app.bus.wait(last_id, timeout=0.1)
                for idx, event in events:
                    last_id = idx
                    if event["type"] == "aborted":
                        self.assertEqual(event["message"], "раскадровка не принята: нет")
                        self.assertFalse(app.running)
                        return
            self.fail("no aborted event")
