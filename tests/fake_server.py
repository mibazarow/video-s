import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from video_s.config import Config
from video_s.server import ServerApp, make_handler


def fake(source, answers):
    print(f"fake: старт {source}", flush=True)
    answer = answers("Тестовый вопрос: продолжать монтаж?")
    print(f"fake: ответ {answer}", flush=True)
    return {"postprod": {"final": {"path": "/Users/mb/Movies/MONTAZ/OUT/video-final.mp4"}}}


state = ServerApp(config=Config.load(), run_job=fake)
httpd = ThreadingHTTPServer(("127.0.0.1", 8766), make_handler(state))
httpd.daemon_threads = True
print("fake daemon http://127.0.0.1:8766", flush=True)
httpd.serve_forever()
