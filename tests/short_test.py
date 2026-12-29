"""Claude's prompts answered from the page when their terminal has room for next to nothing of them. On
2026-12-29, on the user's phone, the page's own bar left 5 rows: some words of an option, no question
and no number, so every button said "The question is not on screen". mute reads such a prompt off a
taller terminal for a moment, which no page sees. On tests/fake/dialog.py; with `claude`, on real
Claudes (Haiku) too.

    uv run --no-project --with aiohttp --with pyte python -I tests/short_test.py [claude]    # port 7710
"""
import asyncio
import json
import os
import sys
import tempfile
import time

import aiohttp
import pyte

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, TESTS, U, call, hook, new_session, screen, sess

COLS, ROWS = 47, 5
WHERE = {"header": "Where", "question": "The page broke because a script of another repository changed, and the fix goes in the plugin's folder. "
         "Where should I make it? The checkout is two commits behind, and this login can't push.", "options": [
             {"label": "Pull, then fix on main", "description": "Fast-forward to the newest main, then put the fix on main, uncommitted, so that the page works again"},
             {"label": "Fix on main, no pull", "description": "Leave the two commits for later and only change the plugin's files"},
             {"label": "Leave it uncommitted", "description": "Write the fix to a patch file and touch nothing else"}]}
PET = {"header": "Pet", "question": "Cats or dogs?", "options": [
    {"label": "Cats", "description": "They mostly look after themselves, and sleep through most of the day"},
    {"label": "Dogs", "description": "They need a walk, whatever the weather, and are glad of it each time"}]}
FRUIT = {"header": "Fruit", "question": "Which fruits do you like?", "multiSelect": True, "options": [
    {"label": "Apples", "description": "Crunchy, and they keep for weeks in a cool place, or a month in a cellar"},
    {"label": "Pears", "description": "Soft, best eaten within days"}, {"label": "Plums", "description": "Small, sweet, in season in September"}]}
COMMAND = "touch /tmp/mute-one /tmp/mute-two /tmp/mute-three && rm -f /tmp/mute-one /tmp/mute-two /tmp/mute-three"
CHOICES = ["Yes", "Yes, and don’t ask again for: touch *", "Yes, and switch to auto mode", "No"]
EDIT = ["Yes", "Yes, and switch to accept edits for this session (shift+tab)", "No"]
CLAUDE = "command claude --model haiku --setting-sources project,local --permission-mode default --settings \"$MUTE_HOOKS\" "

failed, made = [], []
tmp = tempfile.mkdtemp(prefix="mute-short.")


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(label)


def run(f, *a, **kw):
    return asyncio.to_thread(f, *a, **kw)


async def until(fn, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if r := await run(fn):
            return r
        await asyncio.sleep(0.1)
    return None


class Page:
    """A session on a phone's page: a terminal of COLS by ROWS, and what it was sent."""

    def __init__(self, name):
        self.name, self.out = name, f"{tmp}/{name}.out"
        self.got, self.sizes = b"", []
        self.pyte = pyte.Screen(COLS, ROWS)
        self.stream = pyte.ByteStream(self.pyte)

    async def open(self, http, **spec):
        open(self.out, "w").close()
        with open(f"{tmp}/{self.name}.json", "w") as f:
            json.dump(spec, f)
        self.sid = await run(new_session, "short-" + self.name, command=f"{sys.executable} {TESTS}/fake/dialog.py {tmp}/{self.name}.json {self.out}")
        made.append(self.sid)
        await until(lambda: "esc to cancel" in screen(self.sid))
        await run(hook, self.sid, {"hook_event_name": "SessionStart", "source": "startup"})
        if "questions" in spec:
            await run(hook, self.sid, {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": spec["questions"]}})
        else:
            await run(hook, self.sid, {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": spec["permission"][0]}})
        await self.connect(http)
        return self

    async def connect(self, http):
        self.ws = await http.ws_connect(f"{U.replace('http', 'ws')}/ws/term/{self.sid}?sizes=1")
        self.reader = asyncio.create_task(self.read())
        await self.resize(ROWS)
        await asyncio.sleep(0.5)
        self.got, self.sizes = b"", []

    async def read(self):
        async for m in self.ws:
            if m.type == aiohttp.WSMsgType.BINARY:
                self.got += m.data
                self.stream.feed(m.data)
            elif (what := json.loads(m.data))["type"] == "size":
                self.sizes.append((what["cols"], what["rows"]))
                self.pyte.resize(what["rows"], what["cols"])

    async def resize(self, rows):
        await self.ws.send_str(json.dumps({"type": "resize", "cols": COLS, "rows": rows}))

    async def answer(self, **body):
        return await run(call, "POST", f"/api/sessions/{self.sid}/answer", body)

    def keys(self):
        return [d["key"] for d in map(json.loads, open(self.out)) if "key" in d]

    def done(self):
        return next((d["done"] for d in map(json.loads, open(self.out)) if "done" in d), None)

    async def step(self, n):
        s = await until(lambda: (s := sess(self.sid)) and s["need"] and s["need"].get("step") == n and s, 6)
        return bool(s), ((await run(sess, self.sid))["need"] or {}).get("step")


async def one(http):
    p = await Page("one").open(http, questions=[WHERE])
    shown = await run(screen, p.sid)
    check("one question on 5 rows: neither it nor an option's number is on screen, as on the phone",
          "more lines" in shown and "Where should" not in shown and "1." not in shown, shown)
    r = await p.answer(action="option", index=1, step=0)
    check("…answered", r.get("said") == "Answered: Fix on main, no pull", r)
    check("…with its key alone", await until(p.done, 3) == ["Fix on main, no pull"] and p.keys() == ["2"], (p.keys(), p.done()))
    await asyncio.sleep(0.4)
    check("…and the page saw nothing of the taller terminal: no other size, no other text",
          not p.sizes and "Leave it" not in p.got.decode() and "wrong list" not in p.got.decode(), (p.sizes, p.got[-300:]))
    check("…its screen is the server's", [line.rstrip() for line in p.pyte.display if line.strip()] == (await run(screen, p.sid)).splitlines(), p.pyte.display)


async def long_foot(http):
    p = await Page("foot").open(http, questions=[WHERE], foot="ctrl+g to edit in Vim · …ellyfish.md · esc to cancel")
    shown = (await run(screen, p.sid)).splitlines()
    check("a last line that wraps, as a plan's does: on 5 rows", shown[-2:] == [" ctrl+g to edit in Vim · …ellyfish.md · esc to", " cancel"], shown)
    r = await p.answer(action="option", index=2, step=0)
    check("…answered", await until(p.done, 3) == ["Leave it uncommitted"], (r, p.keys()))


async def replayed(http):
    p = await Page("replay").open(http, questions=[WHERE])
    before = (await run(screen, p.sid)).splitlines()
    r = await p.answer(action="options", indices=[0], step=0)  # refused, once it has looked
    check("a refused answer: no key sent", r.get("error") == 400 and not p.keys(), (r, p.keys()))
    await asyncio.sleep(0.4)
    check("…and the terminal is as it was", (await run(screen, p.sid)).splitlines() == before, await run(screen, p.sid))
    q = Page("replay")
    q.sid = p.sid
    await q.connect(http)
    check("…so is the one a page opens afterwards", [line.rstrip() for line in q.pyte.display if line.strip()] == before, q.pyte.display)


async def three(http):
    p = await Page("three").open(http, questions=[WHERE, PET, FRUIT])
    r = await p.answer(action="option", index=2, step=0)
    check("three questions: the first", r.get("said") == "Answered: Leave it uncommitted" and r.get("done") is False, r)
    ok, at = await p.step(1)
    check("…the page goes on to the second, which 5 rows don't show", ok, at)
    await p.ws.send_bytes(b"1")  # answered in the terminal
    await until(lambda: len(p.keys()) == 2)
    r = await p.answer(action="option", index=1, step=1)
    check("…answered in the terminal: a tap on it is refused", r.get("error") == 409 and "moved on" in r.get("text", ""), r)
    ok, at = await p.step(2)
    check("…and the page shows the third", ok, at)
    r = await p.answer(action="options", indices=[0, 2], step=2)
    check("…its boxes, none on screen but the first's", r.get("said") == "Answered: Apples, Plums", r)
    ok, at = await p.step(3)
    review = ((await run(sess, p.sid))["need"] or {}).get("review")
    check("…the review, with every answer", ok and review == [["Where", "Leave it uncommitted"], ["Pet", "Cats"], ["Fruit", "Apples, Plums"]], (at, review))
    r = await p.answer(action="submit", step=3)
    check("…and Submit", r.get("done") is True and await until(p.done, 3) == ["Leave it uncommitted", "Cats", "Apples, Plums", "submitted"], (r, p.done()))


async def boxes(http):
    p = await Page("boxes").open(http, questions=[FRUIT])
    await p.ws.send_bytes(b"1")  # ticked in the terminal
    await until(lambda: p.keys() == ["1"])
    r = await p.answer(action="options", indices=[1], step=0)
    check("a box ticked in the terminal, out of sight: unticked", r.get("said") == "Answered: Pears" and await until(p.done, 4) == ["Pears"], (r, p.done(), p.keys()))


async def twice(http):
    p = await Page("twice").open(http, questions=[WHERE, PET])
    a = await asyncio.gather(*(p.answer(action="option", index=0, step=0) for _ in range(3)))
    ok, _ = await p.step(1)
    check("three taps at once: one answer", sorted(r.get("error", 200) for r in a) == [200, 409, 409] and p.keys() == ["1"] and ok, (a, p.keys()))


async def moved(http):
    p = await Page("moved").open(http, questions=[WHERE])
    tap = asyncio.create_task(p.answer(action="option", index=1, step=0))
    await asyncio.sleep(0.05)
    await p.resize(9)  # the keyboard goes away
    r = await tap
    await asyncio.sleep(0.6)
    size = (await run(call, "GET", f"/api/sessions/{p.sid}/screen"))["size"]
    check("the page changes size meanwhile: answered, and the size is the page's",
          r.get("said") == "Answered: Fix on main, no pull" and p.sizes == [(COLS, 9)] and size == [COLS, 9] and "The end." in "\n".join(p.pyte.display), (r, p.sizes, size, p.pyte.display))


async def permission(http):
    pages = await asyncio.gather(*(Page(f"perm-{n}").open(http, permission=[COMMAND, choices])
                                   for n, choices in (("always", CHOICES), ("deny", CHOICES), ("edit", EDIT))))
    always, deny, edit = pages
    r = await always.answer(action="always")
    check("a permission, “don’t ask again” out of sight: Always", r.get("said") == "Allowed it from now on" and await until(always.done, 3) == [CHOICES[1]], (r, always.done()))
    r = await deny.answer(action="deny")
    check("…Deny is its No, not another list's in the conversation", r.get("ok") and await until(deny.done, 3) == ["No"], (r, deny.done()))
    r = await edit.answer(action="always")
    check("…without such a choice: Always says so, and accepts nothing wider", r.get("error") == 409 and "no “always”" in r.get("text", "") and not edit.keys(), (r, edit.keys()))
    r = await edit.answer(action="allow")
    check("…and Allow still works", r.get("ok") and await until(edit.done, 3) == ["Yes"], (r, edit.done()))


async def real(http, name, prompt, answers, logged):
    """A real Claude, on 5 rows from its question on."""
    p = Page("claude-" + name)
    p.sid = await run(new_session, "short-claude-" + name, cwd=str(ROOT), command=CLAUDE + json.dumps(prompt))
    made.append(p.sid)
    if not await until(lambda: (s := sess(p.sid)) and s["bucket"] == "needs", 50):
        check(f"claude, {name}: it asked", False, await run(screen, p.sid))
        return
    await asyncio.sleep(0.8)
    await p.connect(http)
    check(f"claude, {name}: cut off", "more lines" in await run(screen, p.sid), await run(screen, p.sid))
    for step, body in enumerate(answers):
        if step:
            ok, at = await p.step(step)
            check(f"claude, {name}: step {step}", ok, at)
        r = await p.answer(**body, **({"step": step} if "index" in body or "indices" in body or body["action"] == "submit" else {}))
        check(f"claude, {name}: {body}", r.get("ok"), r)
    check(f"claude, {name}: the page saw no other size", not p.sizes, p.sizes)
    log = lambda: any(logged in e.get("text", "") for e in call("GET", f"/api/sessions/{p.sid}/log"))
    check(f"claude, {name}: it took “{logged}”", await until(log, 25), [e.get("text") for e in await run(call, "GET", f"/api/sessions/{p.sid}/log")][-4:])


def asks(*qs):
    return ("Use the AskUserQuestion tool ONCE, with exactly this input, and after I answer reply with one word: " + json.dumps({"questions": [{"multiSelect": False, **q} for q in qs]}))


async def main():
    async with aiohttp.ClientSession() as http:
        jobs = [one(http), long_foot(http), replayed(http), three(http), boxes(http), twice(http), moved(http), permission(http)]
        if "claude" in sys.argv[1:]:
            jobs += [real(http, "one", asks(WHERE), [{"action": "option", "index": 1}], "Fix on main, no pull"),
                     real(http, "three", asks(WHERE, PET, FRUIT), [{"action": "option", "index": 2}, {"action": "option", "index": 1},
                                                                  {"action": "options", "indices": [0, 2]}, {"action": "submit"}], "Leave it uncommitted; Dogs; Apples, Plums"),
                     real(http, "command", f"Run this exact command with the Bash tool, nothing else: {COMMAND}", [{"action": "always"}], "Allowed it from now on")]
        for r in await asyncio.gather(*jobs, return_exceptions=True):
            if isinstance(r, BaseException):
                check("no crash", False, repr(r))


try:
    asyncio.run(main())
finally:
    for sid in made:
        call("DELETE", f"/api/sessions/{sid}")
print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
