import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from video_s.config import Config
from video_s.pipeline import PipelineAborted
from video_s.server import EventBus, LineWriter, ServerApp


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


class TestStageEvents(unittest.TestCase):
    def test_stage_line_emits_event_and_log(self):
        bus = EventBus()
        writer = LineWriter(bus)
        writer.write("stage:transcribe Транскрипт: 303 сегмента\n")
        events = [event for _, event in bus.wait(0, timeout=0.01)]
        self.assertEqual(events[0]["type"], "stage")
        self.assertEqual(events[0]["stage"], "transcribe")
        self.assertEqual(events[0]["text"], "Транскрипт: 303 сегмента")
        self.assertEqual(events[1], {"type": "log", "line": "Транскрипт: 303 сегмента"})


class TestLLMStatus(unittest.TestCase):
    def test_reports_loaded_model(self):
        class FakeLLM:
            def __init__(self):
                self.config = SimpleNamespace(model="Qwen4-UD-Q8")

            def list_models(self, timeout=15):
                return [{"id": "Qwen4-UD-Q8", "status": {"value": "loaded"}}]

        with tempfile.TemporaryDirectory() as td:
            app = ServerApp(config=Config(root=Path(td)), llm=FakeLLM())
            status = app.llm_status()
        self.assertTrue(status["ok"])
        self.assertEqual(status["model"], "Qwen4-UD-Q8")
        self.assertEqual(status["loaded"], ["Qwen4-UD-Q8"])


class TestAnswers(unittest.TestCase):
    def test_exact_yes_skips_chat(self):
        def fake(source, answers, brief=""):
            return {"answer": answers("Что поправить?"),
                    "postprod": {"final": {"path": "/tmp/final.mp4"}}}

        def no_chat(message, question, context, llm):
            raise AssertionError("chat must not be called for exact да")

        with tempfile.TemporaryDirectory() as td:
            app = ServerApp(config=Config(root=Path(td)), run_job=fake,
                            llm=object(), chat_fn=no_chat)
            app.start("a.mp4")
            last_id = 0
            deadline = time.time() + 5
            while time.time() < deadline:
                events = app.bus.wait(last_id, timeout=0.1)
                for idx, event in events:
                    last_id = idx
                    if event["type"] == "question":
                        app.answer("да")
                    if event["type"] == "done":
                        self.assertFalse(app.running)
                        return
            self.fail("no done event")

    def test_chat_reply_keeps_question_then_yes(self):
        def fake(source, answers, brief=""):
            return {"answer": answers("Транскрипт: оставить как есть?"),
                    "postprod": {"final": {"path": "/tmp/final.mp4"}}}

        def chat(message, question, context, llm):
            self.assertEqual(question, "Транскрипт: оставить как есть?")
            self.assertIn("question", context)
            return "reply", "Транскрипт — это расшифровка речи."

        with tempfile.TemporaryDirectory() as td:
            app = ServerApp(config=Config(root=Path(td)), run_job=fake,
                            llm=object(), chat_fn=chat)
            app.start("a.mp4")
            last_id = 0
            asked = False
            replied = False
            answered = False
            deadline = time.time() + 5
            while time.time() < deadline:
                events = app.bus.wait(last_id, timeout=0.1)
                for idx, event in events:
                    last_id = idx
                    if event["type"] == "question" and not asked:
                        asked = True
                        app.answer("что значит транскрипт?")
                    elif event["type"] == "chat":
                        self.assertEqual(event["text"], "Транскрипт — это расшифровка речи.")
                        replied = True
                    elif event["type"] == "chat_pending" and event["on"] is False and replied and not answered:
                        answered = True
                        app.answer("да")
                    elif event["type"] == "done":
                        self.assertTrue(replied)
                        return
            self.fail("no done event")

    def test_chat_decision_reaches_runner(self):
        def fake(source, answers, brief=""):
            return {"answer": answers("Раскадровка верна?"),
                    "postprod": {"final": {"path": "/tmp/final.mp4"}}}

        def chat(message, question, context, llm):
            return "answer", "да"

        with tempfile.TemporaryDirectory() as td:
            app = ServerApp(config=Config(root=Path(td)), run_job=fake,
                            llm=object(), chat_fn=chat)
            app.start("a.mp4")
            last_id = 0
            asked = False
            deadline = time.time() + 5
            while time.time() < deadline:
                events = app.bus.wait(last_id, timeout=0.1)
                for idx, event in events:
                    last_id = idx
                    if event["type"] == "question" and not asked:
                        asked = True
                        app.answer("конечно, оставляй")
                    if event["type"] == "done":
                        self.assertFalse(app.running)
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

    def test_error_event_has_human_text(self):
        def fake(source, answers, brief=""):
            raise RuntimeError("LLMError: URLError: <urlopen error [Errno 65] No route to host>")

        with tempfile.TemporaryDirectory() as td:
            app = ServerApp(config=Config(root=Path(td)), run_job=fake)
            app.start("a.mp4")
            last_id = 0
            deadline = time.time() + 5
            while time.time() < deadline:
                events = app.bus.wait(last_id, timeout=0.1)
                for idx, event in events:
                    last_id = idx
                    if event["type"] == "error":
                        self.assertIn("Нет связи", event["human"])
                        self.assertTrue(event["hint"])
                        self.assertIn("Нет связи", app.status()["error"])
                        self.assertFalse(app.running)
                        return
            self.fail("no error event")
