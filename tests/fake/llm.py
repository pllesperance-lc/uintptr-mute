#!/usr/bin/env python3
"""A stand-in model for opencode's tests: an OpenAI-compatible /v1/chat/completions that does what
the last message says, so no real model is called.

    python3 llm.py <port> [<log file>]

    run: <command>      calls the shell tool with it, then says "Ran it."
    run2: <command>     calls it twice at once, the second with "-2" at its end
    long:               calls the shell tool with a command of 300,000 characters
    write: <path>       calls the write tool, then says "Wrote it."
    ask one             asks one question; ask many: three at once (a choice, several, own words)
    sub: <message>      hands <message> to a subagent
    slow                writes for some 20 s
    fail                answers HTTP 400
    anything else       "You said: …"
"""
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = open(sys.argv[2], "a") if len(sys.argv) > 2 else None
ONE = [{"question": "Which colour should the button be?", "header": "Colour", "options": [
    {"label": "Red", "description": "Loud"}, {"label": "Blue", "description": "Calm"}]}]
MANY = ONE + [
    {"question": "Which sizes do we need?", "header": "Sizes", "multiple": True, "options": [
        {"label": "Small", "description": "16 px"}, {"label": "Medium", "description": "24 px"}, {"label": "Large", "description": "32 px"}]},
    {"question": "What should it say?", "header": "Label", "options": [
        {"label": "Save", "description": "Short"}, {"label": "Save changes", "description": "Clear"}]}]


def text_of(content):
    if isinstance(content, str):
        return content
    return " ".join(p.get("text", "") for p in content or [] if isinstance(p, dict))


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = b'{"object": "list", "data": [{"id": "scripted", "object": "model"}]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if LOG:
            LOG.write(json.dumps(req) + "\n")
            LOG.flush()
        messages, tools = req.get("messages", []), {t["function"]["name"] for t in req.get("tools") or []}
        said = next((text_of(m["content"]) for m in reversed(messages) if m["role"] == "user"), "").strip()
        after_tool = bool(messages) and messages[-1]["role"] == "tool"
        if not tools:
            return self.stream(["A made-up title"])
        if after_tool:
            return self.stream(["Wrote it." if "write:" in said else "Ran it." if "run:" in said else "Thanks: " + text_of(messages[-1]["content"])[:200]])
        if "sub:" in said:
            return self.call("subagent", {"agent": "general", "description": "A small job", "prompt": said.split("sub:", 1)[1].strip()})
        if "long:" in said:
            return self.call("shell", {"command": "echo " + "x" * 300_000})
        if "run2:" in said:
            command = said.split("run2:", 1)[1].strip().splitlines()[0]
            return self.call("shell", {"command": command}, {"command": command + "-2"})
        if "run:" in said:
            return self.call("shell", {"command": said.split("run:", 1)[1].strip().splitlines()[0], "description": "Runs what was asked"})
        if "write:" in said:
            return self.call("write", {"path": said.split("write:", 1)[1].split()[0], "content": "one\ntwo\n"})
        if "ask many" in said or "ask one" in said:
            return self.call("question", {"questions": MANY if "ask many" in said else ONE})
        if "fail" in said:
            body = b'{"error": {"message": "The stand-in refuses", "type": "invalid_request_error"}}'
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if "slow" in said:
            return self.stream([f"line {i}\n" for i in range(80)], 0.25)
        return self.stream(["You said: ", said[-300:]])

    def begin(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def chunk(self, delta, finish=None):
        self.wfile.write(b"data: " + json.dumps({"id": "c1", "object": "chat.completion.chunk", "created": int(time.time()), "model": "scripted",
                                                 "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}).encode() + b"\n\n")
        self.wfile.flush()

    def end(self, finish):
        self.chunk({}, finish)
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def stream(self, parts, pause=0.02):
        self.begin()
        try:
            self.chunk({"role": "assistant", "content": ""})
            for part in parts:
                self.chunk({"content": part})
                time.sleep(pause)
            self.end("stop")
        except OSError:  # interrupted
            if LOG:
                LOG.write('"cut off"\n')
                LOG.flush()

    def call(self, name, *calls):
        self.begin()
        self.chunk({"role": "assistant", "content": None, "tool_calls": [
            {"index": i, "id": f"call_{time.time_ns()}_{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}} for i, args in enumerate(calls)]})
        self.end("tool_calls")


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
