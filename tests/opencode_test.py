"""opencode in mute, through mute's plugin in it (bin/opencode-mute), on the real opencode 2.x with
a stand-in for its model:

    uv run --no-project --with aiohttp python -I tests/opencode_test.py

Its own mute (port 7723, not beside unlock_test.py) on a made-up computer (tests/ocbox.py): your
opencode, its conversations and its models are not touched. What it checks: working, waiting for
you, done, failed; permissions allowed once, always, denied, denied with a word, answered in its
own terminal, one of a subagent's, two at once; its questions, one by one; Stop, what is queued, a
file; another conversation on its screen; mute restarted meanwhile; the computer restarted; closed
while it works; the plugins you have; another computer; `[opencode] plugin = false`.

Parts of it alone: `… opencode_test.py permissions two questions turns restarts reboot far off`.
"""
import json
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ocbox import FAR_SERVICE, Box, answer, call, give, idle, needs, one, send, state, until, wait  # noqa: E402  (first: it says where mute is)
from common import U, screen  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra != "" and not ok else ""), flush=True)


def start(b, name="oc"):
    sid = call("POST", "/api/sessions", {"name": name, "cwd": str(b.work), "agent": "opencode"})["id"]
    return sid, wait(sid, lambda s: s["hooks"], 60)


def log(sid):
    return [x["text"] for x in call("GET", f"/api/sessions/{sid}/log")]


def basics(b, sid, s):
    check("opencode started: it is known by its plugin, and waits for you", s and (s["agent"], s["state"], s["bucket"]) == ("opencode", "idle", "done"), s)
    check("its start is in the log once", log(sid)[-1] == "opencode started" and not any("read from" in x for x in log(sid)), log(sid))
    check("a plugin of yours still loads", (b.home / "mine-loaded").exists())
    send(sid, "hello there")
    s = idle(sid, "hello there")
    check("a first message, typed on its home screen: answered, its last words known, to review",
          s and (s["last_message"], s["last_prompt"], s["seen"], s["state"]) == ("You said: hello there", "hello there", False, "done"), s)
    r = send(sid, "and\nagain, on two lines")
    s = idle(sid, "two lines")
    check("another, handed to it by the plugin", r.get("ok") and s and s["last_prompt"] == "and again, on two lines", (r, s))


def permissions(b, sid):
    made = b.work / "made"

    def ask(message, **how):
        send(sid, message)
        n = needs(sid, "permission")
        return n and n["need"], n and answer(sid, request=n["need"]["request"], **how)
    n, r = ask(f"run: touch {made}", action="allow")
    check("a permission: the command, and what always would cover",
          n and (n["tool"], n["input"]["command"], n["always"], n["title"]) == ("Bash", f"touch {made}", ["touch *"], "Run a command?"), n)
    s = idle(sid, "Ran it")
    check("allowed from the page: it ran, and the turn ended", r and r.get("done") and s and made.exists(), (r, s))
    made.unlink(missing_ok=True)
    n, r = ask(f"run: touch {made}", action="deny")
    s = idle(sid)
    check("denied: it did not run, its turn is over, and the log says it once", s and not made.exists() and log(sid)[-1] == "Denied it", log(sid)[-3:])
    n, r = ask(f"run: touch {made}", action="deny", text="use another name")
    s = idle(sid, "Ran it")
    check("denied with a word: the model is told", s and not made.exists() and "use another name" in str(b.asked()[-1]), b.asked()[-1])
    n, r = ask(f"write: {b.work}/w1.txt", action="always")
    s = idle(sid, "Wrote it")
    check("an edit: always covers every edit, and says so", n and n["title"] == "Edit w1.txt?" and n["always"] == ["every edit"] and "every edit" in log(sid)[-2], (n, log(sid)[-3:]))
    send(sid, f"write: {b.work}/w2.txt")
    s = wait(sid, lambda s: s["state"] == "needs" or (b.work / "w2.txt").exists() and s["state"] == "done")
    check("so the next edit isn't asked", s and s["state"] == "done", s)
    n, r = ask("long:", action="deny")
    check("a very long command comes with its end cut, and says so", n and 100_000 < len(n["input"]["command"]) < 101_000 and "more characters: see the terminal" in n["input"]["command"], n and len(n["input"]["command"]))
    idle(sid)
    # in its terminal
    send(sid, f"run: touch {made}")
    n = needs(sid, "permission")
    until(lambda: "Allow once" in screen(sid), 10)
    give(sid, "")  # Enter: Allow once
    s = idle(sid, "Ran it")
    check("answered in its terminal: known here too", n and s and made.exists() and "Allowed it" in log(sid)[-2], log(sid)[-3:])
    r = answer(sid, action="allow")
    check("nothing to answer then", r.get("error") == 409, r)
    made.unlink(missing_ok=True)
    # Two at once: a second tap, on the first one's button, must not allow the second.
    send(sid, f"run2: touch {made}")
    n = needs(sid, "permission")
    first = n and n["need"]["request"]
    answer(sid, action="allow", request=first)
    n2 = needs(sid, "permission", first)
    check("two commands at once: the second is asked once the first is answered", n2 and n2["need"]["input"]["command"].endswith("-2"), n2)
    r = answer(sid, action="allow", request=first)
    check("an answer to the first is not one to the second", r.get("error") == 409 and one(sid)["state"] == "needs", r)
    answer(sid, action="deny", text="not that one", request=n2 and n2["need"]["request"])
    idle(sid)
    check("each got its own answer", made.exists() and not (b.work / "made-2").exists())
    made.unlink(missing_ok=True)
    # a subagent's
    send(sid, f"sub: run: touch {made}")
    n = needs(sid, "permission")
    time.sleep(1.5)  # the turn that started it ends meanwhile
    s = one(sid)
    check("a subagent's permission is asked here, and still after the turn ended", n and s["state"] == "needs" and str(made) in s["need"]["input"]["command"], s)
    r = answer(sid, action="allow")
    check("and answered", r.get("done") and until(made.exists, 10), r)
    check("then it is done", idle(sid) is not None)
    made.unlink(missing_ok=True)


def two(b, sid):
    """One background server runs the commands of every opencode there is: each must still know the
    session it is in, for mute-notify and mute-state."""
    other, _ = start(b, "other")
    who = {}
    for i in (other, sid):
        f = b.work / f"who-{i}"
        send(i, f"run: printenv MUTE_SESSION MUTE_URL > {f}; $MUTE_BIN/mute-notify 'from {i}'")
        n = needs(i, "permission")
        check("a permission is asked in the session it is for, only there", n and [s["id"] for s in state()["sessions"] if s["state"] == "needs"] == [i], state()["sessions"])
        answer(i, action="allow")
        idle(i, "Ran it")
        who[i] = f.read_text().split() if f.exists() else None
    check("two opencodes: each one's commands have their own session", who == {i: [i, U] for i in (other, sid)}, who)
    notes = {n.get("session"): i for n in state()["notes"] for i in who if f"from {i}" in str(n)}
    check("and mute-notify says which", notes == {i: i for i in who}, state()["notes"])
    call("DELETE", f"/api/sessions/{other}")


def questions(b, sid):
    def ask(text):
        send(sid, text)
        return (needs(sid, "question") or {}).get("need") or {}
    n = ask("ask one")
    check("a question, with its options", n.get("title") == "Which colour should the button be?" and [o["label"] for o in n["questions"][0]["options"]] == ["Red", "Blue"], n)
    r = answer(sid, action="option", index=5)
    check("no such option", r.get("error") == 400 and one(sid)["state"] == "needs", r)
    r = answer(sid, action="option", index=1, step=0)
    s = idle(sid, "Thanks")
    check("an option picked: the model has it", r.get("done") and s and "Blue" in s["last_message"] and log(sid)[-2] == "Answered: Blue", (r, s and s["last_message"], log(sid)[-3:]))
    ask("ask one")
    r = answer(sid, action="other", text="Green, please", step=0)
    s = idle(sid, "Green, please")
    check("in your own words", r.get("done") and s, r)
    ask("ask one")
    answer(sid, action="deny")
    s = idle(sid)
    check("dismissed", s and log(sid)[-1] in ("Dismissed the question", "Thanks: ") or "dismiss" in str(log(sid)[-3:]).lower(), log(sid)[-3:])
    n = ask("ask many")
    r1 = answer(sid, action="option", index=0, step=0)
    s1 = one(sid)
    check("three questions: the first answered, the second is next", len(n.get("questions") or []) == 3 and r1.get("done") is False and s1["need"]["step"] == 1, (n, r1))
    r = answer(sid, action="option", index=0, step=0)
    check("a second tap on the first is refused", r.get("error") == 409, r)
    answer(sid, action="options", indices=[0, 2], step=1)
    answer(sid, action="other", text="Keep it", step=2)
    s2 = one(sid)
    check("then the review", s2["need"]["step"] == 3 and s2["need"]["review"] == [["Colour", "Red"], ["Sizes", "Small, Large"], ["Label", "Keep it"]], s2["need"])
    r = answer(sid, action="submit", step=3)
    s = idle(sid, "Thanks")
    check("sent: the model has all three", r.get("done") and s and all(x in s["last_message"] for x in ("Red", "Small", "Large", "Keep it")), s and s["last_message"])
    check("and the log", "Colour: Red; Sizes: Small, Large; Label: Keep it" in log(sid)[-2], log(sid)[-3:])


def turns(b, sid):
    send(sid, "slow")
    s = wait(sid, lambda s: s["state"] == "working")
    time.sleep(1)
    r = send(sid, "what was queued")
    check("told something while it works: queued", s and r.get("queued"), r)
    r = call("POST", f"/api/sessions/{sid}/stop", {})
    s = idle(sid, "what was queued")
    check("Stop ends the turn at once, and what was queued goes", r.get("stopped") and s, (r, log(sid)[-5:]))
    check("the log says who stopped it", "Interrupted it" in log(sid)[-5:], log(sid)[-5:])
    check("nothing is left on its line", "what was queued" not in screen(sid).split("Build")[-1], screen(sid))
    send(sid, "slow")
    wait(sid, lambda s: s["state"] == "working")
    time.sleep(1)
    send(sid, "queued again")
    give(sid, "\x1b", enter=False)
    time.sleep(0.3)
    give(sid, "\x1b", enter=False)
    s = idle(sid, "queued again")
    check("stopped in its terminal: what was queued goes too", s, one(sid))
    send(sid, "fail")
    s = needs(sid, "error")
    check("a turn that fails: with what went wrong", s and "The stand-in refuses" in s["need"]["title"], s and s["need"])
    r = send(sid, "carry on")
    s = idle(sid, "carry on")
    check("told to go on", r.get("ok") and s and s["state"] == "done", (r, s))
    q = urllib.request.Request(f"{U}/api/sessions/{sid}/files?name=notes.txt", method="POST", data=b"the notes say 42")
    f = json.load(urllib.request.urlopen(q))
    send(sid, f"read this {f['path']}")
    s = idle(sid, "read this")
    check("a file given with a message goes as a file, not as a path", s and "notes.txt]" in s["last_prompt"] and "/files/" not in s["last_prompt"] and "the notes say 42" in str(b.asked()[-1]["messages"][-1]),
          (s and s["last_prompt"], str(b.asked()[-1]["messages"][-1])[-600:]))


def restarts(b, sid):
    send(sid, "run: sleep 0.1")
    n = needs(sid, "permission")
    b.stop()
    b.start()
    s = wait(sid, lambda s: s["state"] == "needs")
    check("mute restarted: the permission still waits", n and s and s["need"]["request"] == n["need"]["request"], s)
    r = until(lambda: (lambda x: x if x.get("ok") else None)(answer(sid, action="allow")), 15, 1)
    check("and is answered", r and idle(sid, "Ran it"), r)
    send(sid, "slow")
    wait(sid, lambda s: s["state"] == "working")
    time.sleep(1)
    b.stop()
    time.sleep(21)
    b.start()
    s = idle(sid, "line 79")
    check("a turn that ended while mute was away is known to have", s and s["state"] == "done", s)


def screens(b, sid):
    old = until(lambda: b.saved()[sid].get("claude_id"), 5)
    give(sid, "/new")
    time.sleep(1)
    give(sid, "")
    s = until(lambda: b.saved()[sid].get("claude_id") == "", 10)
    check("a new conversation on its screen: the old one is not this session's any more", re.match("ses_", old or "") and s, b.saved()[sid])
    r = call("POST", f"/api/sessions/{sid}/send", {"text": "a new one"})
    s = idle(sid, "a new one")
    new = until(lambda: b.saved()[sid].get("claude_id"), 5)
    check("and the next has its own", r.get("ok") and s and new and new != old, (old, new, r))
    return new


def reboot(b, sid, cid):
    b.reboot()
    s = wait(sid, lambda s: s["hooks"], 60)
    check("the computer restarted: opencode is back", s and s["agent"] == "opencode", (s, log(sid)[-3:]))
    ok = until(lambda: b.saved()[sid].get("claude_id") == cid and "a new one" in screen(sid), 30)
    check("in the conversation it was in", ok, (cid, b.saved()[sid], screen(sid)))
    check("and the log says so", any("opencode carries on its conversation" in x for x in log(sid)), log(sid)[-3:])
    r = send(sid, "still there?")
    check("which goes on", idle(sid, "still there?"), r)


def killed(b, sid):
    """opencode killed, then a Claude started in the same terminal: its hooks are heard."""
    pid = next(p for p in b.pids() if "opencode --session" in open(f"/proc/{p}/cmdline").read().replace("\0", " ") and "dtach" not in open(f"/proc/{p}/cmdline").read())
    os.kill(pid, 9)
    time.sleep(2.2)  # a scan
    call("POST", f"/api/hook/{sid}", {"hook_event_name": "SessionStart", "source": "startup", "session_id": "11111111-2222-3333-4444-555555555555"})
    s = one(sid)
    check("opencode killed, then a Claude there: heard at once", s["agent"] == "claude" and s["hooks"], s)
    call("POST", f"/api/hook/{sid}", {"hook_event_name": "SessionEnd", "session_id": "11111111-2222-3333-4444-555555555555"})
    give(sid, f"opencode --session {b.cid}")
    check("and an opencode again", wait(sid, lambda s: s["agent"] == "opencode" and s["hooks"], 20), one(sid))
    until(lambda: b.saved()[sid].get("claude_id") == b.cid, 5)


def closing(b, sid):
    send(sid, "slow")
    wait(sid, lambda s: s["state"] == "working")
    time.sleep(1)
    before = b.asked().count("cut off")
    call("DELETE", f"/api/sessions/{sid}")
    check("closed while it works: its turn ends too, though opencode's server goes on",
          until(lambda: b.asked().count("cut off") > before, 5) and one(sid) is None, b.asked().count("cut off"))


def far(b):
    """On another computer (the fake ssh): the plugin goes with mute, and talks to its socket."""
    b.opencode(b.far, FAR_SERVICE)
    r = call("POST", "/api/hosts", {"ssh": "box", "name": "box"}, timeout=120)
    ok = until(lambda: next((h for h in state()["hosts"] if h["name"] == "box" and h["state"] == "online"), None), 90)
    check("another computer is there", ok, (r, state()["hosts"]))
    made = b.work / "far-made"
    sid = call("POST", "/api/sessions", {"name": "far", "cwd": str(b.work), "agent": "opencode", "host": "box"})["id"]
    s = wait(sid, lambda s: s["hooks"], 60)
    check("opencode there is known by its plugin", s and s["agent"] == "opencode", (one(sid), "@" in sid and screen(sid)))
    send(sid, f"run: touch {made}")
    n = needs(sid, "permission")
    r = answer(sid, action="allow", request=n and n["need"]["request"])
    check("a permission there is answered here", r.get("done") and idle(sid, "Ran it") and made.exists(), r)
    send(sid, "slow")
    wait(sid, lambda s: s["state"] == "working")
    time.sleep(1)
    r = call("POST", f"/api/sessions/{sid}/stop", {})
    check("and stopped", r.get("stopped"), r)
    call("DELETE", "/api/hosts/box", timeout=120)
    check("removed", until(lambda: not state()["hosts"], 30), state()["hosts"])


def main():
    only = sys.argv[1:]
    b = Box()
    try:
        b.start()
        sid, s = start(b)
        basics(b, sid, s)
        for part in (permissions, two, questions, turns, restarts):
            if not only or part.__name__ in only:
                part(b, sid)
        if not only or "reboot" in only:
            b.cid = screens(b, sid)
            reboot(b, sid, b.cid)
            killed(b, sid)
            closing(b, sid)
        if not only or "far" in only:
            far(b)
        errors = [ln for ln in b.log().splitlines() if "ERROR" in ln or "Traceback" in ln]
        check("no error in mute's log", not errors, errors[:3])
        if fails:
            print(b.log()[-6000:])
    finally:
        b.close()
    if not only or "off" in only:
        b = Box(plugin=False)
        try:
            b.start()
            sid = call("POST", "/api/sessions", {"name": "off", "cwd": str(b.work), "agent": "opencode"})["id"]
            s = wait(sid, lambda s: s["fg"] == "opencode", 30)
            time.sleep(8)
            s = one(sid)
            check("[opencode] plugin = false: read from the terminal, as before", s["agent"] == "opencode" and not s["hooks"] and (b.home / "mine-loaded").exists(), s)
        finally:
            b.close()
    print("ALL OK" if not fails else f"{fails} FAILED")
    sys.exit(bool(fails))


main()
