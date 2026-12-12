import unittest
from types import SimpleNamespace
from unittest import mock

from video_s import dialog


class FakeLLM:
    def __init__(self, content=None, error=None):
        self.content = content
        self.error = error
        self.messages = None

    def chat(self, messages, temperature=None, max_tokens=None):
        self.messages = messages
        if self.error:
            raise self.error
        return SimpleNamespace(content=self.content)


class TestDialog(unittest.TestCase):
    def test_reply(self):
        llm = FakeLLM('```json\n{"action":"reply","text":"Это расшифровка речи."}\n```')
        action, text = dialog.decide("что это?", "Транскрипт?", {"question": "Транскрипт?"}, llm)
        self.assertEqual(action, "reply")
        self.assertEqual(text, "Это расшифровка речи.")
        self.assertIn("Транскрипт?", llm.messages[1]["content"])

    def test_answer_normalized(self):
        llm = FakeLLM('{"action":"answer","text":" Да "}')
        self.assertEqual(dialog.decide("ок", "Резать?", {}, llm), ("answer", "да"))

    def test_freeform_answer_passthrough(self):
        llm = FakeLLM('{"action":"answer","text":"нет, убери блок про хостинг"}')
        self.assertEqual(dialog.decide("нет, убери хостинг", "Резать?", {}, llm),
                         ("answer", "нет, убери блок про хостинг"))

    def test_bad_json_falls_back_to_yes(self):
        llm = FakeLLM("не json")
        self.assertEqual(dialog.decide("да", "Резать?", {}, llm), ("answer", "да"))

    def test_bad_json_unknown_message_asks_again(self):
        llm = FakeLLM("не json")
        action, text = dialog.decide("а что тут?", "Резать?", {}, llm)
        self.assertEqual(action, "reply")
        self.assertIn("Не понял", text)

    def test_llm_error_falls_back(self):
        llm = FakeLLM(error=RuntimeError("offline"))
        self.assertEqual(dialog.decide("нет", "Резать?", {}, llm), ("answer", "нет"))

    def test_context_reads_work(self):
        with mock.patch("video_s.dialog._read_json") as read:
            read.side_effect = [
                {"stage": "PLAN_DRAFT"},
                {"segments": [{"text": "привет", "end": 10},
                              {"text": "пока", "end": 20}]},
                {"blocks": [{"from_seg": 1, "to_seg": 2, "verdict": "cut",
                             "reason": "оффтоп", "quote_first": "а", "quote_last": "б"}]},
            ]
            ctx = dialog.build_context("/tmp/work", "Резать?", "бриф")
        self.assertEqual(ctx["stage"], "PLAN_DRAFT")
        self.assertEqual(ctx["transcript"]["segments"], 2)
        self.assertIn("cut", ctx["storyboard"][0])
        self.assertEqual(ctx["brief"], "бриф")


if __name__ == "__main__":
    unittest.main()
