"""What is on a phone's line to an agent is never lost, cut, sent twice or sent to another one (a review's
findings, 2026-12-27): its draft has the agent picked and the pictures, is tried again when it could not be
saved, goes through as the page is left, and is not for being gone that a session's is dropped; a message
sent leaves no copy; one a Stop gives back goes before what was typed since, with its pictures, wherever the
page is by then; Stop pressed twice stops once. On tests/fake/box.py, an agent with Claude's box.
On the throwaway mute (tests/test-server, port 7710).

    uv run --no-project --with playwright==1.63.0 python -I tests/line_ui.py /tmp/shots [firefox|webkit]
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from playwright.sync_api import sync_playwright

from ui import BASE, BROWSER, OUT, PHONE, ROOT, call, check, finish, launch, made, project, sess, session, watch

PROMPT = "Write a story about a lighthouse.\nNo ghosts."
LINE = ".tellbar textarea"
with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
    f.write(PROMPT)
BOX = f"python3 -I {ROOT}/tests/fake/box.py {f.name} turns"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201"
                    "5d8b0ad50000000049454e44ae426082")


def until(fn, timeout=7.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


def draft(i):
    return call("GET", "/api/state")["prefs"].get(f"draft.{i}") or {}


def working(sid):
    return sess(sid)["state"] == "working"


try:
    pid = project("Line")
    a = session("l-first", project=pid, command=BOX)
    b = session("l-second", project=pid, command=BOX)
    check("two agents at work", until(lambda: working(a) and working(b), 10))
    page = f"{BASE}/#/project/{pid}"
    with sync_playwright() as pw:
        br = launch(pw)

        def phone(url=page):
            pg = watch(br.new_context(viewport=PHONE, has_touch=True, is_mobile=BROWSER != "firefox").new_page())
            pg.goto(url)
            pg.wait_for_selector(LINE)
            return pg

        def text(pg):
            return pg.input_value(LINE)

        def leave(pg):  # another page of mute, and back
            pg.goto(f"{BASE}/#/inbox")
            pg.wait_for_selector(".tellbar", state="detached")
            pg.goto(page)
            pg.wait_for_selector(LINE)

        def picked(pg):
            return pg.input_value(".tellbar select")

        def chips(pg):
            return pg.locator(".tellbar .attached .chip").count()

        pg = phone()

        # The agents' menu opens: its mousedown is its own.
        pg.evaluate("() => addEventListener('mousedown', e => { window.held = [e.target.tagName, e.defaultPrevented]; })")
        pg.locator(".tellbar select").click()
        check("the agents' menu gets its tap", pg.evaluate("window.held") == ["SELECT", False], pg.evaluate("window.held"))
        pg.keyboard.press("Escape")
        pg.evaluate("() => document.querySelector('.tdoing button').dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }))")
        check("…while Stop's leaves the keyboard alone", pg.evaluate("window.held") == ["BUTTON", True], pg.evaluate("window.held"))

        # The agent picked is the draft's: another browser, or this one opened again, sends it there.
        first = picked(pg)
        other = b if first == a else a
        pg.select_option(".tellbar select", other)
        pg.fill(LINE, "Drop the old table\nand run it\nagain")
        check("a draft says which agent it is for", until(lambda: draft(pid).get("sid") == other), draft(pid))
        tall = pg.evaluate("s => document.querySelector(s).offsetHeight", LINE)
        far = phone()
        check("…picked where it is opened again", picked(far) == other and text(far) == "Drop the old table\nand run it\nagain", (picked(far), other, text(far)))
        far.evaluate("p => loadLog(p, true)", pid)
        far.wait_for_timeout(500)
        now = far.evaluate("s => document.querySelector(s).offsetHeight", LINE)
        check("…its line stays tall when the project's log comes in", now == tall > 60, (now, tall))
        far.close()
        pg.select_option(".tellbar select", first)
        check("…and follows the menu", until(lambda: draft(pid).get("sid") == first), draft(pid))

        # Not saved: kept, and tried again. Left at once: it goes through.
        pg.route("**/api/prefs", lambda r: r.abort())
        pg.fill(LINE, "Typed in a tunnel")
        pg.wait_for_timeout(1200)
        leave(pg)
        check("a draft the server didn't get is still there", text(pg) == "Typed in a tunnel" and draft(pid).get("text") != "Typed in a tunnel", (text(pg), draft(pid)))
        pg.unroute("**/api/prefs")
        check("…and gets there once it can", until(lambda: draft(pid).get("text") == "Typed in a tunnel", 9), draft(pid))
        pg.fill(LINE, "Typed just before leaving")
        pg.goto("about:blank")
        check("typed, then the page left at once: saved", until(lambda: draft(pid).get("text") == "Typed just before leaving"), draft(pid))
        pg.goto(page)
        pg.wait_for_selector(LINE)

        # Whole, or not at all.
        long = "All of it. " * 600 + "The end."
        pg.fill(LINE, long)
        check("a long message is kept whole", until(lambda: draft(pid).get("text") == long), len(draft(pid).get("text", "")))
        leave(pg)
        check("…and comes back whole", text(pg) == long, len(text(pg)))
        far = "Too much. " * 2500
        pg.fill(LINE, far)
        check("one too long is said to be", until(lambda: "Too long to keep" in pg.inner_text("#toast")), pg.inner_text("#toast"))
        check("…no part of it kept", until(lambda: not draft(pid)), len(draft(pid).get("text", "")))
        leave(pg)
        check("…but still on this page", text(pg) == far, len(text(pg)))
        pg.fill(LINE, "")

        # A session on its way back (mute, or the computer, restarted) keeps its draft.
        away, old = f"away{os.getpid()}", f"old{os.getpid()}"
        call("PATCH", "/api/prefs", {f"draft.{away}": {"text": "for later", "t": round(time.time())}, f"draft.{old}": {"text": "long ago", "t": 1}})
        pg.wait_for_timeout(400)
        pg.fill(LINE, "something")
        check("the draft of a session not there now stays, one of long ago goes", until(lambda: not draft(old)) and draft(away).get("text") == "for later", (draft(old), draft(away)))
        call("PATCH", "/api/prefs", {f"draft.{away}": None})

        # Sent: no copy of it left, even when the page is drawn anew before the answer. What was typed since stays.
        pg.evaluate("""() => { const f = fetch; window.sends = 0; window.fetch = async (u, o) => { const r = await f(u, o);
            if (String(u).endsWith('/send')) { sends++; view.replaceChildren(); render(); window.redrawn = document.querySelector('.tellbar textarea').value; } return r; }; }""")
        pg.fill(LINE, "Only once")
        check("(its draft is there)", until(lambda: draft(pid).get("text") == "Only once"))
        pg.press(LINE, "Enter")
        check("(the page drawn anew has it from the draft)", until(lambda: pg.evaluate("window.redrawn") == "Only once"), pg.evaluate("window.redrawn"))
        check("sent, and gone from the line", until(lambda: "Only once" in "".join(sess(first)["queued"])) and until(lambda: text(pg) == ""), text(pg))
        check("…and from the draft", until(lambda: not draft(pid)), draft(pid))
        pg.reload()
        pg.wait_for_selector(LINE)
        pg.evaluate("""() => { const f = fetch; window.fetch = async (u, o) => { const r = await f(u, o);
            if (String(u).endsWith('/send')) { const l = document.querySelector('.tellbar textarea'); l.value += ' and more'; l.dispatchEvent(new Event('input', { bubbles: true })); } return r; }; }""")
        pg.fill(LINE, "Sent")
        pg.press(LINE, "Enter")
        check("what was typed meanwhile stays, alone", until(lambda: text(pg) == "and more"), text(pg))
        pg.reload()
        pg.wait_for_selector(LINE)
        pg.fill(LINE, "")
        for t in list(sess(first)["queued"]):
            call("PATCH", f"/api/sessions/{first}", {"unqueue": t})

        # Stop: the message comes back before what was typed since; a second tap does nothing.
        pg.select_option(".tellbar select", first)
        pg.fill(LINE, "And then the garden")
        call("POST", f"/api/sessions/{first}/send", {"text": "The queued one"})
        pg.wait_for_selector(".tdoing [data-act=stop]")
        stops = []
        pg.on("request", lambda r: stops.append(r.url) if r.url.endswith("/stop") else None)
        pg.evaluate("() => { const b = () => document.querySelector('.tdoing [data-act=stop]'); b().click(); b().click(); }")
        check("Stop says it is on its way", until(lambda: pg.locator(".tdoing [data-act=stop]:disabled").count() == 1 or not working(first), 2))
        check("the message is back before what was typed since", until(lambda: text(pg) == f"{PROMPT}\nAnd then the garden"), text(pg))
        check("…and said so", "before what you were writing" in pg.inner_text("#toast"), pg.inner_text("#toast"))
        pg.screenshot(path=f"{OUT}/line-stopped.png")
        check("the queued message goes, and works on", until(lambda: sess(first)["last_prompt"] == "The queued one" and working(first)), sess(first)["last_prompt"])
        pg.evaluate("() => document.querySelector('.tdoing [data-act=stop]')?.click()")
        pg.wait_for_timeout(700)
        check("tapped twice, it stopped once", len(stops) == 1 and working(first), (len(stops), sess(first)["state"]))

        # With a picture; and with the page left meanwhile.
        pg.fill(LINE, "")
        pg.select_option(".tellbar select", other)
        pg.wait_for_timeout(1200)
        pg.locator(".tdoing [data-act=stop]").tap()
        check("the other one stopped too", until(lambda: text(pg) == PROMPT), text(pg))
        pg.set_input_files(".tellbar input[type=file]", {"name": "shot.png", "mimeType": "image/png", "buffer": PNG})
        pg.wait_for_selector(".tellbar .attached .chip")
        pg.fill(LINE, "What is wrong here")
        check("a draft has its pictures", until(lambda: len(draft(pid).get("files", [])) == 1), draft(pid))
        pg.reload()
        pg.wait_for_selector(LINE)
        check("…back with it", until(lambda: chips(pg) == 1) and text(pg) == "What is wrong here", (chips(pg), text(pg)))
        pg.press(LINE, "Enter")
        check("sent with its picture", until(lambda: sess(other)["last_prompt"] == "What is wrong here [Image #1]") and until(lambda: chips(pg) == 0 and text(pg) == ""), (sess(other)["last_prompt"], chips(pg)))
        pg.select_option(".tellbar select", other)
        pg.locator(".tdoing [data-act=stop]").tap()
        check("stopped, it is back with its picture", until(lambda: text(pg) == "What is wrong here" and chips(pg) == 1), (text(pg), chips(pg)))
        pg.screenshot(path=f"{OUT}/line-picture.png")
        pg.press(LINE, "Enter")
        check("…and sent again with it", until(lambda: working(other) and sess(other)["last_prompt"] == "What is wrong here [Image #1]"), sess(other)["last_prompt"])
        until(lambda: text(pg) == "")
        pg.select_option(".tellbar select", other)
        pg.wait_for_timeout(1200)
        pg.evaluate("() => { document.querySelector('.tdoing [data-act=stop]').click(); location.hash = '#/inbox'; }")
        check("stopped as the page is left: kept", until(lambda: draft(pid).get("text") == "What is wrong here" and draft(pid).get("sid") == other), draft(pid))
        pg.goto(page)
        pg.wait_for_selector(LINE)
        check("…on the line it came from, with its picture", until(lambda: text(pg) == "What is wrong here" and chips(pg) == 1 and picked(pg) == other), (text(pg), chips(pg), picked(pg)))
        pg.press(LINE, "Enter")
        check("(sent once more)", until(lambda: working(other)) and until(lambda: text(pg) == ""), text(pg))
        pg.select_option(".tellbar select", other)
        pg.wait_for_timeout(1200)
        pg.evaluate("""() => { const f = fetch; window.fetch = async (u, o) => { const r = await f(u, o); if (String(u).endsWith('/stop')) throw new TypeError('gone'); return r; };
            document.querySelector('.tdoing [data-act=stop]').click(); }""")
        check("stopped, the reply lost: back on the line all the same", until(lambda: text(pg) == "What is wrong here" and chips(pg) == 1), (text(pg), chips(pg)))
        pg.fill(LINE, "")
        pg.locator(".tellbar [data-act=detach]").tap()
        check("nothing left on it, nothing kept", until(lambda: not draft(pid)), draft(pid))
        br.close()
finally:
    os.unlink(f.name)
    call("PATCH", "/api/prefs", {f"draft.{i}": None for _, i in made})
    finish()
