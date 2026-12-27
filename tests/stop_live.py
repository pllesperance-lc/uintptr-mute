"""Stop with a real Claude Code (Haiku), at a phone's width: at once after the prompt, which Claude puts
back in its box and mute takes out, long, pasted or with a picture; and in the middle of a command, with
a message queued. A prompt being changed in the terminal after an Esc is set aside (Ctrl+S) for a message
from the page, then back; a denial's note and a queued message go one after the other. If a Claude update
changes its box, this is what says so.

    uv run --no-project --with aiohttp python -I tests/stop_live.py

Costs a few Haiku calls. Your own settings' hooks are left out (--setting-sources project,local).
"""
import asyncio
import json
import os
import struct
import sys
import threading
import time
import urllib.request
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aiohttp

from common import U, ROOT, call, new_session, screen, sess

PROMPT = ("Write a 300 word story about a lighthouse, straight away, and make the keeper somebody who has never once "
          "seen the sea before taking the job there.\nSecond line: keep it cheerful.\nThird line: no ghosts.")
LONG = ("Write a long story about a lighthouse keeper who had never once seen the sea before taking the job there, and who has to learn "
        "every part of it alone: the lamp, the lens, the fog signal, the log, the stores, the boat, the birds, the storms and the quiet. "
        "Make it warm, and let the reader see the place through the eyes of somebody who grew up far inland among fields and dry hills.")
LINES = "Write a long story, with this in it.\n" + "\n".join(f"- point {i}" for i in range(6))
failed = []


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(label)


def until(fn, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


def claude(name, then):
    sid = new_session(name, cwd=str(ROOT), command='stty cols 47 rows 36; command claude --model haiku --setting-sources project,local '
                      '--permission-mode default --allowedTools "Bash(sleep:*)" --settings "$MUTE_HOOKS"')
    try:
        check(f"{name}: Claude is up", until(lambda: sess(sid)["hooks"], 25), screen(sid)[-300:])
        time.sleep(1.5)
        then(sid)
    except Exception as e:  # noqa: BLE001 - a thread's
        check(f"{name}: ran to its end", False, repr(e))
    finally:
        call("DELETE", f"/api/sessions/{sid}")


def typed(sid, data):
    async def go():
        async with aiohttp.ClientSession() as http, http.ws_connect(f"{U.replace('http', 'ws')}/ws/term/{sid}") as ws:
            await ws.send_bytes(data)
            await asyncio.sleep(0.3)
    asyncio.run(go())


def box(sid):
    return "".join(screen(sid).rpartition("❯")[2].partition("───")[0].split())


def given_back(prompt):
    def then(sid):
        call("POST", f"/api/sessions/{sid}/send", {"text": prompt})
        until(lambda: sess(sid)["state"] == "working", 10)
        r = call("POST", f"/api/sessions/{sid}/stop")
        check(f"given back whole: {prompt[:24]!r}, {len(prompt)} characters", r.get("prompt") == prompt, r)
        check("…out of its box", box(sid) == "", screen(sid)[-400:])
    return then


def picture(sid):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 96, 96, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + bytes((220, 0, 0)) * 96) * 96)) + chunk(b"IEND", b""))
    req = urllib.request.Request(f"{U}/api/sessions/{sid}/files?name=red.png", method="POST", data=data, headers={"Content-Type": "application/octet-stream"})
    path = json.load(urllib.request.urlopen(req, timeout=30))["path"]
    call("POST", f"/api/sessions/{sid}/send", {"text": f"Which colour is this? One word. {path}"})
    check("a picture sent", until(lambda: "[Image #1]" in sess(sid)["last_prompt"], 10), sess(sid)["last_prompt"])
    r = call("POST", f"/api/sessions/{sid}/stop")
    check("…given back with its message", r.get("prompt") == "Which colour is this? One word." and [f["path"] for f in r.get("files", [])] == [path], r)
    check("…out of its box", box(sid) == "", screen(sid)[-400:])
    call("POST", f"/api/sessions/{sid}/send", {"text": f"{r['prompt']} {r['files'][0]['path']}"})
    check("…and sent again, seen", until(lambda: "red" in sess(sid)["last_message"].lower(), 40), sess(sid)["last_message"])


def changed(sid):
    call("POST", f"/api/sessions/{sid}/send", {"text": LONG})
    until(lambda: sess(sid)["state"] == "working", 10)
    call("POST", f"/api/sessions/{sid}/send", {"text": "Reply with just the word PLUM."})
    typed(sid, b"\x1b")
    typed(sid, b" No ghosts.")
    time.sleep(3.5)
    check("Esc in the terminal, the prompt being changed: what is queued waits", box(sid).endswith("Noghosts.") and len(sess(sid)["queued"]) == 1, screen(sid)[-400:])
    call("PATCH", f"/api/sessions/{sid}", {"unqueue": "Reply with just the word PLUM."})
    for word in ("KIWI", "PEAR"):
        call("POST", f"/api/sessions/{sid}/send", {"text": f"Reply with just the word {word}."})
        check("…a message from the page goes alone", until(lambda: word in sess(sid)["last_message"], 40) and sess(sid)["last_prompt"] == f"Reply with just the word {word}.", (sess(sid)["last_prompt"], sess(sid)["last_message"]))
        check("…the prompt back in the box, with its changes", until(lambda: box(sid).startswith("Writealongstory") and box(sid).endswith("Noghosts."), 3), screen(sid)[-500:])


def denied(sid):
    call("POST", f"/api/sessions/{sid}/send", {"text": "Run this exact bash command, nothing else: touch mute-stop-live-never"})
    until(lambda: sess(sid)["state"] == "working", 10)
    r = call("POST", f"/api/sessions/{sid}/send", {"text": "Reply with just the word GRAPE."})
    check("a message queued before a permission is asked", r.get("queued") is True and until(lambda: sess(sid)["state"] == "needs" and "want to" in screen(sid), 30), (r, screen(sid)[-400:]))
    call("POST", f"/api/sessions/{sid}/answer", {"action": "deny", "text": "Reply with just the word LEMON."})
    check("a denial's note goes alone", until(lambda: "LEMON" in sess(sid)["last_message"], 40) and not (ROOT / "mute-stop-live-never").exists(), (sess(sid)["last_prompt"], sess(sid)["last_message"]))
    check("…then the queued message", until(lambda: "GRAPE" in sess(sid)["last_message"], 40) and sess(sid)["last_prompt"] == "Reply with just the word GRAPE.", (sess(sid)["last_prompt"], sess(sid)["last_message"]))


def early(sid):
    call("POST", f"/api/sessions/{sid}/send", {"text": PROMPT})
    until(lambda: sess(sid)["state"] == "working", 10)
    r = call("POST", f"/api/sessions/{sid}/stop")
    check("stopped before it said anything", r.get("stopped") is True, r)
    check("the prompt comes back whole", r.get("prompt") == PROMPT, r)
    check("Claude's box is empty", "lighthouse" not in screen(sid).rpartition("❯")[2], screen(sid)[-500:])
    call("POST", f"/api/sessions/{sid}/send", {"text": "Reply with just the word PINEAPPLE."})
    check("the next message goes alone", until(lambda: sess(sid)["last_prompt"] == "Reply with just the word PINEAPPLE.", 10), sess(sid)["last_prompt"])
    check("…and is answered", until(lambda: "PINEAPPLE" in sess(sid)["last_message"], 40), sess(sid)["last_message"])


def tool(sid):
    call("POST", f"/api/sessions/{sid}/send", {"text": "Run this exact bash command in the foreground, nothing else: sleep 45"})
    check("a command running", until(lambda: sess(sid)["activity"] not in ("", "Thinking"), 25), sess(sid)["activity"])
    time.sleep(1)
    r = call("POST", f"/api/sessions/{sid}/send", {"text": "Reply with just the word MANGO."})
    check("a message queued", r.get("queued") is True, r)
    r = call("POST", f"/api/sessions/{sid}/stop")
    check("stopped in the middle of it, nothing to give back", r.get("ok") is True and r.get("prompt") == "", r)
    check("the queued message is sent and answered", until(lambda: "MANGO" in sess(sid)["last_message"], 40), (sess(sid)["last_prompt"], sess(sid)["last_message"]))


threads = [threading.Thread(target=claude, args=x) for x in (("stop-early", early), ("stop-tool", tool), ("stop-long", given_back(LONG)),
                                                         ("stop-pasted", given_back(LINES)), ("stop-picture", picture), ("stop-changed", changed), ("stop-denied", denied))]
for t in threads:
    t.start()
for t in threads:
    t.join()
print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
