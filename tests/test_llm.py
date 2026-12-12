import json
import unittest
from unittest import mock

from video_s.llm import LLMClient, LLMConfig, LLMError, LLMResponse, qwen4_config


def make_config():
    return LLMConfig(base_url="http://test.local/v1", model="test-model", timeout_s=5)


def ok_body(content="ok", model="test-model", prompt_tokens=10, completion_tokens=5):
    return {
        "id": "chatcmpl-1",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": prompt_tokens + completion_tokens},
    }


class TestChat(unittest.TestCase):
    def test_url_method_payload_and_parsing(self):
        calls = []

        def transport(url, payload, timeout):
            calls.append({"url": url, "payload": payload, "timeout": timeout})
            return 200, ok_body(content="привет", prompt_tokens=12, completion_tokens=7)

        client = LLMClient(make_config(), transport=transport)
        resp = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["url"], "http://test.local/v1/chat/completions")
        self.assertEqual(calls[0]["payload"]["model"], "test-model")
        self.assertEqual(calls[0]["payload"]["messages"], [{"role": "user", "content": "hi"}])
        self.assertEqual(calls[0]["payload"]["temperature"], 0.2)
        self.assertEqual(calls[0]["payload"]["max_tokens"], 8192)
        self.assertIsInstance(resp, LLMResponse)
        self.assertEqual(resp.content, "привет")
        self.assertEqual(resp.model, "test-model")
        self.assertEqual(resp.prompt_tokens, 12)
        self.assertEqual(resp.completion_tokens, 7)
        self.assertGreater(resp.latency_s, 0)
        self.assertEqual(resp.raw_usage["prompt_tokens"], 12)

    def test_chat_template_kwargs_included(self):
        calls = []

        def transport(url, payload, timeout):
            calls.append(payload)
            return 200, ok_body()

        cfg = LLMConfig(base_url="http://test.local/v1", model="m", chat_template_kwargs={"enable_thinking": False})
        client = LLMClient(cfg, transport=transport)
        client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(calls[0]["chat_template_kwargs"], {"enable_thinking": False})

    def test_missing_content_raises(self):
        def transport(url, payload, timeout):
            return 200, {"choices": [{"index": 0, "message": {"role": "assistant", "content": ""}}], "usage": {}}

        client = LLMClient(make_config(), transport=transport)
        with self.assertRaises(LLMError):
            client.chat([{"role": "user", "content": "hi"}])

    def test_5xx_then_success_two_calls(self):
        calls = []

        def transport(url, payload, timeout):
            calls.append(1)
            if len(calls) == 1:
                return 503, {"error": "overloaded"}
            return 200, ok_body()

        client = LLMClient(make_config(), transport=transport)
        resp = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(calls), 2)
        self.assertEqual(resp.content, "ok")

    def test_timeout_bounded_two_calls(self):
        calls = []

        def transport(url, payload, timeout):
            calls.append(1)
            raise TimeoutError("timed out")

        client = LLMClient(make_config(), transport=transport)
        with self.assertRaises(LLMError):
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(calls), 2)

    def test_4xx_no_retry(self):
        calls = []

        def transport(url, payload, timeout):
            calls.append(1)
            return 400, {"error": "bad request"}

        client = LLMClient(make_config(), transport=transport)
        with self.assertRaises(LLMError):
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(calls), 1)

    def test_5xx_twice_raises(self):
        calls = []

        def transport(url, payload, timeout):
            calls.append(1)
            return 500, {"error": "boom"}

        client = LLMClient(make_config(), transport=transport)
        with self.assertRaises(LLMError):
            client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(calls), 2)


class TestConfig(unittest.TestCase):
    @mock.patch("video_s.llm.LLMClient.list_models")
    def test_prefers_loaded_qwen4(self, list_models):
        list_models.return_value = [
            {"id": "Qwen4-35B-A3B", "status": {"value": "unloaded"}},
            {"id": "Qwen4-UD-Q8", "status": {"value": "loaded"}},
        ]
        cfg = qwen4_config(base_url="http://test.local/v1",
                           model="Qwen4-35B-A3B", prefer_loaded=True)
        self.assertEqual(cfg.model, "Qwen4-UD-Q8")

    @mock.patch("video_s.llm.LLMClient.list_models")
    def test_keeps_configured_when_loaded(self, list_models):
        list_models.return_value = [
            {"id": "Qwen4-35B-A3B", "status": {"value": "loaded"}},
        ]
        cfg = qwen4_config(base_url="http://test.local/v1",
                           model="Qwen4-35B-A3B", prefer_loaded=True)
        self.assertEqual(cfg.model, "Qwen4-35B-A3B")

    def test_transport_error_includes_url(self):
        def transport(url, payload, timeout):
            raise OSError("boom")

        client = LLMClient(make_config(), transport=transport)
        with self.assertRaises(LLMError) as ctx:
            client.chat([{"role": "user", "content": "hi"}])
        self.assertIn("http://test.local/v1/chat/completions", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
