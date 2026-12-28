"""A stand-in ntfy server, so that nothing in the tests reaches a real one.

    python3 -I tests/fake/ntfy_mock.py PORT LOG      # for tests/test-server; the tests call serve()

GET /<topic>/json streams a Slack-like message, then one tagged "mute" (which mute must ignore).
POST / publishes, as ntfy's JSON does: each message is a line of LOG. `answer`, in serve()'s
result, is the status it gives them; `refused` counts those not taken.
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MESSAGES = [
    {"id": "m1", "event": "message", "topic": "test", "title": "Slack · Sam Rivera", "message": "can you look at PR #482 before the release?", "click": "https://example.slack.com/archives/C1/p1700000000"},
    {"id": "m2", "event": "message", "topic": "test", "title": "🤖 mute · something", "message": "pushed by mute itself", "tags": ["mute"]},
]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if not self.path.partition("?")[0].endswith("/json"):
            return
        try:
            self.say({"id": "o1", "event": "open", "topic": "test"})
            time.sleep(1)
            for m in MESSAGES:
                self.say(m)
            while True:
                time.sleep(30)
                self.say({"event": "keepalive"})
        except OSError:
            pass

    def say(self, msg):
        self.wfile.write(json.dumps(msg).encode() + b"\n")
        self.wfile.flush()

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        status = self.server.answer
        if status == 200:
            msg = json.loads(body)
            assert self.path == "/" and msg["topic"] and isinstance(msg["message"], str), (self.path, msg)
            with self.server.log.open("a") as f:
                f.write(json.dumps(msg, ensure_ascii=False) + "\n")
        else:
            self.server.refused += 1
        self.send_response(status)
        if status in (301, 302):
            self.send_header("Location", "/moved")
        self.end_headers()
        self.wfile.write(b'{"id":"x"}' if status == 200 else b'{"error":"told to refuse"}')


def serve(port, log, answer=200):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.log, server.answer, server.refused = Path(log), answer, 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    serve(int(sys.argv[1]), sys.argv[2])
    threading.Event().wait()
