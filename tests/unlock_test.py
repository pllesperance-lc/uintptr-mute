"""After a restart of the computer, sessions wait for ubw (the user's Bitwarden client) to be
unlocked, where their login profile would ask its password in every shell.

    uv run --no-project --with aiohttp python -I tests/unlock_test.py

Runs its own throwaway mute on port 7723, on a made-up computer (tests/reboot.py), restarted over
and over:
- without ubw, or with one never set up, its sessions come back at once, as before;
- with ubw locked, none does, and nothing is ever typed at its password prompt; they stay saved
  through a restart of mute, and of the computer; the page is told how many;
- Unlock brings one back, for its shell to ask; once the password is given, all come back by
  themselves, each Claude in its conversation; the same with ubw unlocked in any other terminal;
- Bring back anyway: each shell asks, each Claude starts once its own was answered, and a restart
  of mute before that loses nothing;
- another computer whose key is in ubw is reached once it is unlocked, and holds its own sessions
  until its own ubw is.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from reboot import Computer, give, sessions, state, until  # noqa: E402
from common import call, screen  # noqa: E402

fails, T0 = 0, time.time()
A, B, C = (f"{x * 8}-0000-4000-8000-000000000000" for x in "abc")


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(f"{time.time() - T0:5.0f}s " + ("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra != "" and not ok else ""), flush=True)


def claudes(*names):
    """Each of them has its Claude, in its own conversation."""
    ss = sessions()
    return all(n in ss and ss[n]["agent"] == "claude" and pc.saved().get(ss[n]["id"], {}).get("claude_id") == want[n] for n in names)


pc = Computer()
want = {"one": A, "two": B, "far": C}
try:
    pc.ubw(installed=False)
    pc.ubw(home=pc.far, installed=False)
    for cid in (A, B):
        pc.conversation(cid)
    pc.start()
    for name in ("one", "two"):
        r = call("POST", "/api/sessions", {"name": name, "resume": want[name]})
        assert r.get("id"), r
    top = call("POST", "/api/projects", {"name": "top"})["id"]
    sub = call("POST", "/api/projects", {"name": "sub", "parent": top})["id"]
    call("POST", "/api/sessions", {"name": "shell", "cwd": str(pc.work), "project": sub})
    check("New session: Claude starts once the profile is done", until(lambda: claudes("one", "two"), 20), pc.log()[-600:])
    ids = {n: s["id"] for n, s in sessions().items()}
    time.sleep(1.2)

    pc.reboot()
    check("without ubw, the sessions come back at once", until(lambda: claudes("one", "two") and "shell" in sessions(), 15), list(sessions()))
    check("…under their ids", {n: s["id"] for n, s in sessions().items()} == ids)
    check("…and nothing waited", "ubw" not in pc.log(), [x for x in pc.log().splitlines() if "ubw" in x])
    time.sleep(1.2)

    pc.ubw(email=False)
    pc.reboot()
    check("with a ubw never set up: at once too", until(lambda: claudes("one", "two"), 15), list(sessions()))
    time.sleep(1.2)

    pc.ubw()
    pc.reboot()
    held = until(lambda: state().get("held"), 10)
    check("with ubw locked, they wait, and the page is told", held and held["count"] == 3 and sorted(held["names"]) == ["one", "shell", "two"], held)
    time.sleep(3)
    check("…none is open, all are saved", not sessions() and set(pc.saved()) == set(ids.values()), (list(sessions()), list(pc.saved())))
    pc.stop()
    pc.start()
    until(lambda: state().get("held"), 10)
    time.sleep(1.5)
    check("…also through a restart of mute", (state()["held"] or {}).get("count") == 3 and set(pc.saved()) == set(ids.values()), state()["held"])
    pc.reboot()
    until(lambda: state().get("held"), 10)
    check("…and of the computer again", (state()["held"] or {}).get("count") == 3)
    call("DELETE", f"/api/projects/{sub}")

    one = call("POST", "/api/held", {"action": "unlock"})
    check("Unlock opens one of them", one.get("id") in ids.values() and state()["held"]["count"] == 2 and state()["held"]["unlock"] == one["id"], one)
    again = call("POST", "/api/held", {"action": "unlock"})
    check("…the same one, asked again", again.get("id") == one["id"] and len(sessions()) == 1)
    check("…whose shell asks the password", until(lambda: "someone@example.com" in screen(one["id"]), 10), screen(one["id"]))
    time.sleep(2)
    check("nothing was typed there", pc.tries() == [], pc.tries())
    give(one["id"], "wrong")
    time.sleep(1)
    check("a wrong one keeps them waiting", state()["held"]["count"] == 2 and pc.tries() == ["wrong"], pc.tries())
    give(one["id"], "hunter2")
    t0 = time.time()
    check("given, they all come back by themselves", until(lambda: not state()["held"] and claudes("one", "two") and "shell" in sessions(), 20),
          (state()["held"], list(sessions()), pc.log()[-900:]))
    print(f"     {time.time() - t0:.1f} s after the password")
    check("one whose project was deleted meanwhile is in the project above", sessions()["shell"]["project"] == top, sessions()["shell"]["project"])
    check("…and only what was typed reached ubw", pc.tries() == ["wrong", "hunter2"], pc.tries())
    check("each Claude's own conversation is no longer kept aside", until(lambda: not any(m["resume"] or m["command"] for m in pc.saved().values()), 5),
          [(m["name"], m["resume"], m["command"]) for m in pc.saved().values()])

    pc.ubw(raw=True)
    pc.reboot()
    until(lambda: state().get("held"), 10)
    (pc.home / ".ubw/unlocked").touch()
    check("unlocked in another terminal: the same", until(lambda: claudes("one", "two") and "shell" in sessions(), 15), list(sessions()))
    time.sleep(1.2)

    for raw in (False, True):
        kind = "ubw's newer prompt" if raw else "ubw's prompt"
        pc.ubw(raw=raw)
        pc.reboot()
        until(lambda: state().get("held"), 10)
        r = call("POST", "/api/held", {"action": "now"})
        check(f"Bring back anyway ({kind}): all open", r.get("ok") and until(lambda: len(sessions()) == 3, 10) and not state()["held"], list(sessions()))
        until(lambda: all("someone@" in screen(i) for i in ids.values()), 10)
        time.sleep(2.5)
        check("…each asks, and nothing was typed there", pc.tries() == [] and not claudes("one") and not claudes("two"), pc.tries())
        check("…a session says it waits for its shell", sessions()["one"]["pending"] and not sessions()["shell"]["pending"])
        if not raw:
            time.sleep(1)
            pc.stop()
            pc.start()
            time.sleep(1.5)
            check("…also after a restart of mute, still nothing", pc.tries() == [] and sessions()["one"]["pending"], pc.tries())
            check("…its conversation can't be opened twice", call("POST", "/api/sessions", {"resume": A}).get("error") == 409)
            pc.reboot()  # before anybody answered
            check("…and the computer's: the conversations are still known", (until(lambda: state().get("held"), 10) or {}).get("count") == 3)
            call("POST", "/api/held", {"action": "now"})
            until(lambda: len(sessions()) == 3 and all("someone@" in screen(i) for i in ids.values()), 15)
        give(ids["two"], "hunter2")
        check("…the password given in one starts its Claude", until(lambda: claudes("two"), 10), pc.log()[-600:])
        if raw:
            check("…and the others, whose prompts go away", until(lambda: claudes("one"), 10), pc.log()[-600:])
        else:
            check("…and only its own", not claudes("one"))
            give(ids["one"], "hunter2")
            check("…the other's once it is answered too", until(lambda: claudes("one"), 10), pc.log()[-600:])
        check("…only the password reached ubw", set(pc.tries()) == {"hunter2"}, pc.tries())
        time.sleep(1.2)

    # The other computer: its key is in ubw here, and it has a ubw of its own.
    (pc.home / ".ubw/unlocked").touch()
    r = call("POST", "/api/hosts", {"ssh": "box", "name": "box"}, timeout=120)
    host = lambda: next(h for h in state()["hosts"] if h["name"] == "box")  # noqa: E731
    check("another computer is added", until(lambda: host()["state"] == "online", 120, 0.5), r)
    pc.conversation(C, pc.far)
    r = call("POST", "/api/sessions", {"name": "far", "resume": C, "host": "box"})
    check("…with a Claude", r.get("id") and until(lambda: sessions().get("far", {}).get("agent") == "claude", 20), r)
    time.sleep(1.5)
    pc.ubw()
    pc.ubw(home=pc.far)
    pc.reboot()
    until(lambda: state().get("held") and host()["state"] == "offline", 15)
    check("after a restart it waits for the key, which ubw has", "ubw" in host()["detail"], host())
    (pc.home / ".ubw/unlocked").touch()
    check("unlocked here, it is reached by itself", until(lambda: host()["state"] == "online", 40, 0.5), host())
    held = until(lambda: host()["held"], 10)
    check("…its own sessions wait for its own ubw", held and held["count"] == 1 and "far" not in sessions(), held)
    r = call("POST", "/api/held", {"action": "unlock", "host": "box"})
    check("…Unlock opens one there", str(r.get("id", "")).endswith("@box") and r.get("host") == "box", r)
    until(lambda: "someone@" in screen(r["id"]), 10)
    check("…the page knows which", (host()["held"] or {}).get("unlock", r["id"]) == r["id"], host()["held"])
    give(r["id"], "hunter2")
    check("…and Claude carries on there", until(lambda: sessions().get("far", {}).get("agent") == "claude", 15), sessions().get("far"))
    check("only the password reached that ubw", pc.tries(pc.far) == ["hunter2"], pc.tries(pc.far))
finally:
    if fails:
        print(pc.log()[-3000:])
    pc.close()
print("ALL OK" if not fails else f"{fails} failed")
sys.exit(1 if fails else 0)
