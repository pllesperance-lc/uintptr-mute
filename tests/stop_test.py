"""Stop (POST /api/sessions/<id>/stop, asked for on 2026-12-23: a phone has no Esc): it interrupts the
turn; the prompt Claude puts back in its box is taken out whole and returned, however it shows there
(wrapped, too tall for the screen, a [Pasted text #1], a picture, drawn late), and kept as the draft of
the line it came from; the next message goes alone. What was queued for the turn's end is sent, alone
too: not into a prompt being changed in the terminal after an Esc, which nothing deletes, nor into a
denial's note. On tests/fake/box.py, an agent with Claude's box. No Claude needed.

    uv run --no-project --with aiohttp python -I tests/stop_test.py    # the throwaway mute (tests/test-server, port 7710)
"""
import asyncio
import os
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aiohttp

from common import TESTS, U, call, new_session, screen, sess

PROMPT = "Write a story.\nIt is about a lighthouse keeper who has never once seen the sea.\nKeep it cheerful."
LONG = " ".join(f"Sentence {i} of a long prompt that has no line break in it." for i in range(12))
LINES = "Write a story.\n" + "\n".join(f"- point {i} of it" for i in range(6))
CJK = "海を一度も見たことのない灯台守が、初めて冬の海辺で過ごす長い物語を、明るい調子で日本語で書いてください。幽霊は出さないでください。"
URL = "https://example.com/a/very/long/address/that/no/phone/can/show/on/one/line?at=all is where the story is"
failed, made, files = [], [], []


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(label)


async def api(method, path, body=None):
    return await asyncio.to_thread(call, method, path, body)


async def until(fn, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if await asyncio.to_thread(fn):
            return True
        await asyncio.sleep(0.1)
    return False


async def agent(name, prompt=PROMPT, how="", cols=0, rows=36):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(prompt)
    files.append(f.name)
    stty = f"stty cols {cols} rows {rows}; " if cols else ""
    sid = await asyncio.to_thread(lambda: new_session(name, command=f"{stty}python3 -I {TESTS}/fake/box.py {f.name} {how}"))
    made.append(sid)
    want = "needs" if "asks" in how else "working"
    check(f"{name}: at work", await until(lambda: sess(sid)["state"] == want and ("proceed" if want == "needs" else "a status line") in screen(sid)), sess(sid)["state"])
    return sid


def sent(sid):
    """What it was sent, its rows put together again."""
    return [x.replace("\n", "") for x in screen(sid).partition("───")[0].split("SENT:")[1:]]


def stop(sid, **body):
    return call("POST", f"/api/sessions/{sid}/stop", body or None)


def send(sid, text):
    return call("POST", f"/api/sessions/{sid}/send", {"text": text})


def box(sid):
    return screen(sid).rpartition("❯")[2].partition("───")[0].strip()


class Terminal:
    """Somebody at the session's terminal."""
    def __init__(self, sid):
        self.sid = sid

    async def __aenter__(self):
        self.http = aiohttp.ClientSession()
        self.ws = await self.http.ws_connect(f"{U.replace('http', 'ws')}/ws/term/{self.sid}")
        self.task = asyncio.create_task(self.read())
        return self.ws.send_bytes

    async def read(self):
        async for _ in self.ws:
            pass

    async def __aexit__(self, *_):
        self.task.cancel()
        await self.http.close()


async def plain():
    a = await agent("plain")
    r = await asyncio.to_thread(stop, a)
    check("Stop ends the turn", r.get("ok") and r.get("stopped") and sess(a)["state"] == "done", r)
    check("…and gives the whole prompt back, line breaks too", r.get("prompt") == PROMPT, r)
    check("…taken out of the agent's box", box(a) == "", screen(a))
    await asyncio.to_thread(send, a, "Do this instead")
    check("…so the next message goes alone", await until(lambda: sent(a) == ["Do this instead"]), sent(a))
    r = await asyncio.to_thread(stop, a)
    check("nothing running: refused", r.get("error") == 409, r)
    sh = await asyncio.to_thread(new_session, "stop-shell")
    made.append(sh)
    check("a shell: refused", stop(sh).get("error") == 409)


async def given_back(name, prompt, how="", cols=47, rows=36):
    sid = await agent(name, prompt, how, cols, rows)
    r = await asyncio.to_thread(stop, sid)
    check(f"{name}: given back whole", r.get("prompt") == prompt, r)
    check(f"{name}: out of its box", await until(lambda: box(sid) == "", 2), screen(sid))
    await asyncio.to_thread(send, sid, "Do this instead")
    check(f"{name}: the next message goes alone", await until(lambda: sent(sid) == ["Do this instead"]), sent(sid))


async def picture():
    sid = await agent("picture", how="turns")
    await asyncio.to_thread(stop, sid)
    req = urllib.request.Request(f"{U}/api/sessions/{sid}/files?name=shot.png", method="POST", data=b"\x89PNG", headers={"Content-Type": "application/octet-stream"})
    path = __import__("json").load(await asyncio.to_thread(urllib.request.urlopen, req))["path"]
    await asyncio.to_thread(send, sid, f"What is wrong here {path}")
    check("picture: at work on it", await until(lambda: sess(sid)["state"] == "working" and sess(sid)["last_prompt"] == "What is wrong here [Image #1]"), sess(sid)["last_prompt"])
    key = f"draft.{sid}"
    await api("PATCH", "/api/prefs", {key: {"text": "typed since", "t": 1}})
    r = await asyncio.to_thread(lambda: stop(sid, draft=key))
    check("picture: the message and the picture are given back", r.get("prompt") == "What is wrong here" and [f["path"] for f in r.get("files", [])] == [path], r)
    d = call("GET", "/api/state")["prefs"].get(key) or {}
    check("…and are the line's draft, before what it had", (d.get("text"), d.get("sid"), [f["path"] for f in d.get("files", [])]) == ("What is wrong here\ntyped since", sid, [path]), d)
    await api("PATCH", "/api/prefs", {key: None})
    # A picture given in the terminal: only Claude's box has it.
    async with Terminal(sid) as type_:
        await type_(b"\x1b[200~" + path.encode() + b"\x1b[201~ look\r")
        await until(lambda: sess(sid)["last_prompt"] == "[Image #1] look")
        r = await asyncio.to_thread(stop, sid)
        check("a picture given in the terminal stays in its box", r.get("left") is True and not r.get("prompt") and "[Image #1] look" in box(sid), (r, screen(sid)))


async def queued():
    b = await agent("queued", how="turns")
    long = "After that, the garden. " + "x" * 5000 + " END"
    r = await asyncio.to_thread(send, b, long)
    check("a message sent meanwhile is queued, whole", r.get("queued") is True and sess(b)["queued"] == [long], r)
    twice = await asyncio.gather(asyncio.to_thread(stop, b), asyncio.to_thread(stop, b))
    check("Stop pressed twice stops once", sorted(x.get("error", 0) for x in twice) == [0, 409], twice)
    check("…and what was queued goes, once", await until(lambda: sess(b)["state"] == "working" and sess(b)["last_prompt"].startswith("After that, the garden.")) and not sess(b)["queued"], sess(b)["last_prompt"][:80])
    await asyncio.sleep(1.5)
    check("…and is left to work", sess(b)["state"] == "working")


async def esc():
    c = await agent("esc", how="turns")
    async with Terminal(c) as type_:
        await asyncio.to_thread(send, c, "Then the garden")
        await type_(b"\x1b")
        await asyncio.sleep(0.5)
        await type_(b" And a dog.")
        await asyncio.sleep(3.5)  # two scans
        check("Esc in the terminal, to change the prompt: what is queued waits", box(c).endswith("And a dog.") and sess(c)["queued"] == ["Then the garden"], screen(c))
        await type_(b"\r")
        check("…for it to be sent", await until(lambda: sess(c)["last_prompt"].endswith("Keep it cheerful. And a dog.")), sess(c)["last_prompt"])
        await type_(b"\x04")
        check("…and follows it", await until(lambda: sess(c)["last_prompt"] == "Then the garden") and not sess(c)["queued"], sess(c)["last_prompt"])


async def aside():
    c = await agent("aside", how="turns")
    async with Terminal(c) as type_:
        await type_(b"\x1b")
        await until(lambda: sess(c)["state"] == "done")
        await asyncio.sleep(0.3)
        await type_(b" And a dog.")
        await until(lambda: box(c).endswith("And a dog."))
        for text in ("Do this first", "And this"):
            await asyncio.to_thread(send, c, text)
            check("a message from the page, meanwhile, goes alone", await until(lambda: sess(c)["last_prompt"] == text), sess(c)["last_prompt"])
            check("…the prompt being changed is back in the box, with its changes", await until(lambda: "never once" in box(c) and box(c).endswith("And a dog.")), screen(c))
            await type_(b"\x04")
            await until(lambda: sess(c)["state"] == "done")
        # Emptied there instead, what is queued has nothing to wait for.
        await type_(b"\r")
        await until(lambda: sess(c)["state"] == "working")
        await asyncio.to_thread(send, c, "Last one")
        await type_(b"\x1b")
        await asyncio.sleep(0.6)
        await type_(b"\x15" * 12)
        check("a box emptied there lets what is queued go", await until(lambda: sess(c)["last_prompt"] == "Last one"), (sess(c)["last_prompt"], screen(c)))


async def deny():
    d = await agent_asking()
    await asyncio.to_thread(call, "POST", f"/api/sessions/{d}/answer", {"action": "deny", "text": "use make tidy"})
    check("a denial's note goes alone, with a message queued", await until(lambda: sess(d)["last_prompt"] == "use make tidy"), (sess(d)["last_prompt"], screen(d)))
    await asyncio.sleep(3.5)
    check("…which waits for its turn's end", sess(d)["queued"] == ["then run the tests"] and sent(d) == ["use make tidy"], (sess(d)["queued"], sent(d)))
    async with Terminal(d) as type_:
        await type_(b"\x04")
        check("…and goes then", await until(lambda: sess(d)["last_prompt"] == "then run the tests"), sess(d)["last_prompt"])


async def agent_asking():
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(PROMPT)
    files.append(f.name)
    sid = await asyncio.to_thread(lambda: new_session("deny", command=f"python3 -I {TESTS}/fake/box.py {f.name} turns asks"))
    made.append(sid)
    await until(lambda: sess(sid)["state"] == "working")
    r = await asyncio.to_thread(send, sid, "then run the tests")
    check("deny: a message queued, then a permission asked", r.get("queued") and await until(lambda: sess(sid)["state"] == "needs" and "proceed" in screen(sid)), (r, screen(sid)))
    return sid


async def main():
    jobs = [plain(), picture(), queued(), esc(), aside(), deny(), given_back("long", LONG), given_back("short screen", LONG, rows=9),
            given_back("pasted", LINES), given_back("pasted wide", LONG + " " + LONG, cols=100), given_back("late", PROMPT, "late"),
            given_back("cjk", CJK), given_back("address", URL, cols=40)]
    for job, r in zip(jobs, await asyncio.gather(*jobs, return_exceptions=True)):
        if r:
            check(f"{job.__name__}: ran to its end", False, repr(r))

try:
    asyncio.run(main())
finally:
    for sid in made:
        call("DELETE", f"/api/sessions/{sid}")
    for name in files:
        os.unlink(name)
print("ALL OK" if not failed else f"{len(failed)} FAILED: {failed}")
sys.exit(1 if failed else 0)
