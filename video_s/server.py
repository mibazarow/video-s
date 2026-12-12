import argparse
import json
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from video_s import dialog
from video_s.app import run as run_app
from video_s.config import Config
from video_s.llm import LLMClient, qwen4_config
from video_s.pipeline import PipelineAborted

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
ANSWER_TIMEOUT_S = 3600


def human_error(message, base=""):
    low = str(message).lower()
    where = f" по адресу {base}" if base else ""
    if "cannot allocate memory" in low or "error initializing filters" in low:
        return ("ffmpeg не смог собрать фильтр.",
                "Нажми «Повторить»: сборка пойдёт частями. План и транскрипт сохранены.")
    if any(k in low for k in ("urlopen", "no route to host", "connection refused",
                              "timed out", "qwen", "llm")):
        return (f"Нет связи с локальной Qwen4{where}.",
                "Проверь, что сервер Qwen запущен и доступен. Транскрипт сохранён; "
                "нажми «Повторить». Поле «Что учесть» не меняй, иначе задача начнётся заново.")
    if "раскадровк" in low or "storyboard" in low:
        return ("Qwen не разметил раскадровку.",
                "Похоже, модель не ответила или не нашла вырезок. Нажми «Повторить» — "
                "раскадровка пересоберётся. «Что учесть» не меняй, чтобы сохранить транскрипт.")
    if "gate1" in low or "out not clean" in low:
        return ("В папке не один mp4 или OUT не пуст.",
                "Оставь ровно один mp4 в MONTAZ и очисти OUT, затем повтори.")
    if "gate4" in low:
        return ("Транскрипт получился пустым или с повторами.",
                "Проверь запись и речь, затем повтори.")
    if "hash" in low or "changed after approval" in low:
        return ("Файл изменился после утверждения.",
                "Нажми «Повторить»: этап пересоберётся с текущими файлами.")
    return ("Монтаж остановился.",
            "Подробности в журнале. Нажми «Повторить» или спроси агента на следующем вопросе. "
            "Поле «Что учесть» не меняй, чтобы продолжить с этого места.")


class EventBus:
    def __init__(self):
        self._events = []
        self._cond = threading.Condition()

    def emit(self, event):
        with self._cond:
            self._events.append(event)
            self._cond.notify_all()

    def wait(self, last_id, timeout=15):
        with self._cond:
            if last_id > len(self._events):
                last_id = 0
            if len(self._events) <= last_id:
                self._cond.wait(timeout)
            events = self._events[last_id:]
            return list(enumerate(events, start=last_id + 1))


class LineWriter:
    def __init__(self, bus):
        self.bus = bus
        self.buf = ""

    def write(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self._emit(line)
        return len(text)

    def flush(self):
        if self.buf.strip():
            self._emit(self.buf)
            self.buf = ""

    def _emit(self, line):
        line = line.rstrip()
        if not line:
            return
        if line.startswith("stage:"):
            name, _, text = line[len("stage:"):].strip().partition(" ")
            self.bus.emit({"type": "stage", "stage": name, "text": text.strip()})
            if text.strip():
                self.bus.emit({"type": "log", "line": text.strip()})
            return
        self.bus.emit({"type": "log", "line": line})
        if line.startswith("render:"):
            digits = "".join(c for c in line.split(":", 1)[1] if c.isdigit())
            if digits:
                self.bus.emit({"type": "progress", "percent": int(digits)})


class ServerApp:
    def __init__(self, config=None, run_job=None, llm=None, chat_fn=None):
        self.config = config or Config.load()
        self.run_job = run_job or self._run
        self.bus = EventBus()
        self._answers = queue.Queue()
        self._lock = threading.Lock()
        self._chat_lock = threading.Lock()
        self._chat_busy = False
        self._pending_question = None
        self.llm = llm
        self.chat_fn = chat_fn or dialog.decide
        self._qid = 0
        self.running = False
        self.source = None
        self.brief = ""
        self.final = None
        self.error = None
        self.error_hint = ""

    def _run(self, source, answers, brief=""):
        llm = self._get_llm()
        print(f"Qwen: {llm.config.base_url} · {llm.config.model}", flush=True)
        return run_app(source, self.config, answers=answers, brief=brief, llm=llm)

    def start(self, source, brief=""):
        brief = str(brief).strip()[:4000]
        with self._lock:
            if self.running:
                raise RuntimeError("монтаж уже идёт")
            self.running = True
            self.source = source
            self.brief = brief
            self.final = None
            self.error = None
            self.error_hint = ""
        self.bus.emit({"type": "job_started", "source": source, "brief": brief})
        if brief:
            self.bus.emit({"type": "log", "line": "Пожелания: " + brief})
        threading.Thread(target=self._job, args=(source, brief), daemon=True).start()

    def _job(self, source, brief):
        old_out = sys.stdout
        writer = LineWriter(self.bus)
        sys.stdout = writer
        try:
            result = self.run_job(source, self.ask, brief)
            final = (((result or {}).get("postprod") or {}).get("final") or {}).get("path")
            self.final = final
            self.running = False
            self.bus.emit({"type": "done", "final": final})
        except PipelineAborted as e:
            self.running = False
            self.bus.emit({"type": "aborted", "message": str(e)})
        except Exception as e:
            human, hint = human_error(e, self.config.llm_base)
            self.error = human
            self.error_hint = hint
            self.running = False
            self.bus.emit({"type": "error", "message": str(e), "human": human, "hint": hint})
        finally:
            writer.flush()
            sys.stdout = old_out
            self.running = False

    def ask(self, prompt):
        self._qid += 1
        qid = self._qid
        with self._lock:
            self._pending_question = prompt
        self.bus.emit({"type": "question", "id": qid, "prompt": prompt})
        try:
            answer = self._answers.get(timeout=ANSWER_TIMEOUT_S)
        except queue.Empty:
            raise RuntimeError("нет ответа от человека")
        finally:
            with self._lock:
                self._pending_question = None
        self.bus.emit({"type": "answer", "id": qid, "answer": answer})
        return answer

    def _get_llm(self):
        if self.llm is None:
            self.llm = LLMClient(qwen4_config(self.config.llm_base, self.config.llm_model,
                                              vision=self.config.vision, prefer_loaded=True))
        return self.llm

    def llm_status(self):
        base = self.config.llm_base
        try:
            client = self._get_llm()
            models = client.list_models(timeout=5)
            loaded = []
            for m in models:
                if not isinstance(m, dict) or not m.get("id"):
                    continue
                if "qwen4" not in str(m["id"]).lower():
                    continue
                status = m.get("status")
                if (m.get("loaded") is True or m.get("state") == "loaded"
                        or (isinstance(status, dict) and status.get("value") == "loaded")):
                    loaded.append(m["id"])
            if loaded and client.config.model not in loaded:
                client.config.model = loaded[0]
            return {"ok": True, "base": base, "model": client.config.model, "loaded": loaded}
        except Exception as e:
            return {"ok": False, "base": base, "model": self.config.llm_model, "error": str(e)}

    def _chat(self, message, question):
        self.bus.emit({"type": "chat_pending", "on": True})
        try:
            work = Path(self.config.root).expanduser() / "work" / Path(self.source).stem
            context = dialog.build_context(work, question, self.brief)
            action, text = self.chat_fn(message, question, context, self._get_llm())
            if action == "answer":
                self._answers.put(text)
            else:
                self.bus.emit({"type": "chat", "role": "agent", "text": text})
        except Exception as e:
            self.bus.emit({"type": "chat", "role": "agent",
                           "text": f"Не смог ответить: {e}. Напиши «да», «нет» или что поправить."})
        finally:
            with self._chat_lock:
                self._chat_busy = False
            self.bus.emit({"type": "chat_pending", "on": False})

    def answer(self, message):
        message = str(message).strip()[:2000]
        if not message:
            raise ValueError("пустой ответ")
        with self._lock:
            if not self.running:
                raise RuntimeError("нет активного монтажа")
            question = self._pending_question
        if not question:
            raise RuntimeError("агент не ждёт ответа")
        low = message.lower().strip(" .!?")
        with self._chat_lock:
            if self._chat_busy:
                raise RuntimeError("агент ещё отвечает")
            if low in ("да", "д", "yes", "y"):
                self._answers.put("да")
                return
            if low in ("нет", "н", "no", "n"):
                self._answers.put("нет")
                return
            self._chat_busy = True
        threading.Thread(target=self._chat, args=(message, question), daemon=True).start()

    def sources(self):
        root = Path(self.config.root).expanduser()
        if not root.exists():
            return []
        return sorted(p.name for p in root.iterdir()
                      if p.is_file() and p.suffix.lower() == ".mp4" and not p.name.startswith("."))

    def status(self):
        return {
            "running": self.running,
            "source": self.source,
            "brief": self.brief,
            "final": self.final,
            "error": self.error,
            "error_hint": self.error_hint,
            "out": str(Path(self.config.root).expanduser() / "OUT"),
            "sources": self.sources(),
        }


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def _cors(self):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Last-Event-ID")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _json(self, code, data):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def _file(self, name, content_type):
            path = UI / name
            if not path.exists():
                self.send_error(404)
                return
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self._cors()
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/api/status":
                self._json(200, state.status())
                return
            if path == "/api/llm":
                self._json(200, state.llm_status())
                return
            if path == "/api/sources":
                self._json(200, {"sources": state.sources()})
                return
            if path == "/api/events":
                self._stream()
                return
            if path in ("/", "/index.html"):
                self._file("index.html", "text/html; charset=utf-8")
                return
            if path == "/app.js":
                self._file("app.js", "application/javascript; charset=utf-8")
                return
            if path == "/styles.css":
                self._file("styles.css", "text/css; charset=utf-8")
                return
            self.send_error(404)

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self._cors()
            self.end_headers()
            try:
                last_id = int(self.headers.get("Last-Event-ID") or 0)
            except ValueError:
                last_id = 0
            try:
                while True:
                    events = state.bus.wait(last_id, timeout=15)
                    if not events:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                        continue
                    for idx, event in events:
                        data = json.dumps(event, ensure_ascii=False)
                        self.wfile.write(f"id: {idx}\ndata: {data}\n\n".encode("utf-8"))
                        last_id = idx
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return

        def do_POST(self):
            path = self.path.split("?", 1)[0]
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                self._json(400, {"error": "bad json"})
                return
            if path == "/api/jobs":
                source = str(payload.get("source", "")).strip()
                if not source:
                    self._json(400, {"error": "source is required"})
                    return
                brief = str(payload.get("brief", ""))[:4000]
                try:
                    state.start(source, brief)
                except RuntimeError as e:
                    self._json(409, {"error": str(e)})
                    return
                self._json(202, {"ok": True, "source": source})
                return
            if path == "/api/answer":
                answer = str(payload.get("answer", "")).strip()
                try:
                    state.answer(answer)
                except ValueError as e:
                    self._json(400, {"error": str(e)})
                    return
                except RuntimeError as e:
                    self._json(409, {"error": str(e)})
                    return
                self._json(200, {"ok": True})
                return
            self.send_error(404)

        def log_message(self, *args):
            pass

    return Handler


class QuietThreadingHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def main(argv=None):
    parser = argparse.ArgumentParser(description="VIDEO-S local daemon")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root")
    args = parser.parse_args(argv)
    config = Config.load()
    if args.root:
        config.root = Path(args.root).expanduser()
    state = ServerApp(config)
    httpd = QuietThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state))
    httpd.daemon_threads = True
    print(f"VIDEO-S daemon: http://127.0.0.1:{args.port}", flush=True)
    print(f"root: {config.root}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
