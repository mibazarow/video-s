import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

DEFAULT_BASE = "http://192.168.1.122:8080/v1"
DEFAULT_MODEL = "Qwen4-35B-A3B"
QWEN4_CHAT_TEMPLATE_KWARGS = {"enable_thinking": False, "reasoning_effort": "off"}


class LLMError(Exception):
    pass


@dataclass
class LLMConfig:
    base_url: str
    model: str
    timeout_s: float = 180
    max_tokens: int = 8192
    temperature: float = 0.2
    vision: bool = False
    chat_template_kwargs: dict | None = None


@dataclass
class LLMResponse:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_s: float
    raw_usage: dict = field(default_factory=dict)


def _default_transport(url, payload, timeout):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {}
        return e.code, body


def _default_get(url, timeout):
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _body_tail(body, limit=300):
    try:
        text = json.dumps(body, ensure_ascii=False)
    except Exception:
        text = str(body)
    return text[-limit:]


class LLMClient:
    def __init__(self, config, transport=None):
        self.config = config
        self._transport = transport or _default_transport

    def chat(self, messages, temperature=None, max_tokens=None):
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": self.config.max_tokens if max_tokens is None else max_tokens,
        }
        if self.config.chat_template_kwargs:
            payload["chat_template_kwargs"] = self.config.chat_template_kwargs

        last_err = None
        for attempt in range(2):
            started = time.perf_counter()
            try:
                status, body = self._transport(url, payload, self.config.timeout_s)
            except Exception as e:
                last_err = f"{type(e).__name__}: {e}"
                continue
            latency = max(time.perf_counter() - started, 1e-6)
            if status >= 500:
                last_err = f"HTTP {status}: {_body_tail(body)}"
                continue
            if status >= 400:
                raise LLMError(f"HTTP {status}: {_body_tail(body)}")
            try:
                choices = body.get("choices") or []
                content = choices[0].get("message", {}).get("content") if choices else None
            except Exception:
                content = None
            if not content or not str(content).strip():
                raise LLMError(f"empty content: {_body_tail(body)}")
            usage = body.get("usage") or {}
            return LLMResponse(
                content=str(content),
                model=str(body.get("model") or self.config.model),
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                latency_s=latency,
                raw_usage=dict(usage),
            )
        raise LLMError(f"{url}: {last_err or 'LLM call failed'}")

    def list_models(self, timeout=15):
        url = self.config.base_url.rstrip("/") + "/models"
        try:
            status, body = _default_get(url, timeout)
        except Exception as e:
            raise LLMError(f"{url}: {type(e).__name__}: {e}")
        if status >= 400:
            raise LLMError(f"{url}: HTTP {status}: {_body_tail(body)}")
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            data = body.get("models") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise LLMError(f"unexpected /models body: {_body_tail(body)}")
        return data


def _is_loaded(model):
    status = model.get("status")
    return (model.get("loaded") is True or model.get("state") == "loaded"
            or (isinstance(status, dict) and status.get("value") == "loaded"))


def default_model(base_url=None):
    """Local Qwen4 only. Never falls back to a non-Qwen model."""
    env = os.environ.get("VIDEO_S_LLM_MODEL")
    if env:
        return env
    base = base_url or os.environ.get("VIDEO_S_LLM_BASE", DEFAULT_BASE)
    client = LLMClient(LLMConfig(base_url=base, model=DEFAULT_MODEL))
    try:
        models = client.list_models()
    except Exception:
        return DEFAULT_MODEL
    ids = [m.get("id") for m in models if isinstance(m, dict) and m.get("id")]
    loaded = [m.get("id") for m in models
              if isinstance(m, dict) and m.get("id") and "qwen4" in str(m.get("id")).lower()
              and _is_loaded(m)]
    if DEFAULT_MODEL in loaded:
        return DEFAULT_MODEL
    if loaded:
        return loaded[0]
    for mid in ids:
        if "qwen4" in mid.lower():
            return mid
    return DEFAULT_MODEL


def qwen4_config(base_url=None, model=None, vision=True, prefer_loaded=False):
    base = base_url or os.environ.get("VIDEO_S_LLM_BASE", DEFAULT_BASE)
    vision_env = os.environ.get("VIDEO_S_VISION")
    if vision_env is not None:
        vision = vision_env.strip() not in ("0", "false", "no", "off")
    chosen = model or DEFAULT_MODEL
    if prefer_loaded:
        try:
            models = LLMClient(LLMConfig(base_url=base, model=chosen)).list_models(timeout=5)
        except Exception:
            models = []
        loaded = [m.get("id") for m in models
                  if isinstance(m, dict) and m.get("id") and "qwen4" in str(m.get("id")).lower()
                  and _is_loaded(m)]
        if loaded and chosen not in loaded:
            chosen = loaded[0]
    return LLMConfig(
        base_url=base,
        model=chosen,
        vision=vision,
        chat_template_kwargs=dict(QWEN4_CHAT_TEMPLATE_KWARGS),
    )
