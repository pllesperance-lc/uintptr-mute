"""A long question on a phone, in its browser: the page's own bar leaves the terminal a few rows, where
Claude's dialog shows neither the question nor an option's number (2026-12-29: every button said "The
question is not on screen"). Its buttons answer, question after question, and the terminal shows
nothing of how mute read it. On tests/fake/dialog.py, on the throwaway mute (tests/test-server, port 7710).

    uv run --no-project --with playwright==1.63.0 python -I tests/short_ui.py /tmp/shots [firefox|webkit]
"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from playwright.sync_api import sync_playwright

from ui import BASE, BROWSER, OUT, ROOT, call, check, finish, hook, launch, sess, session, watch

QUESTIONS = [
    {"header": "Where", "question": "The page broke because a script of another repository changed, and the fix goes in the plugin's folder. Where should I make it? "
     "The checkout is on main but two commits behind, and this computer's login only has read access, so I can't push. One of the two commits drops a setting "
     "your config still uses: once pulled, pushes stop at the next restart until you set the new one.", "options": [
         {"label": "Pull, then fix on main (Recommended)", "description": "Fast-forward to the newest main, then put the fix on main, uncommitted, so that the page works again "
          "with the next restart. Your config needs the new setting for pushes to keep working."},
         {"label": "Fix on main, no pull", "description": "Leave the two commits for later and only change the plugin's files"},
         {"label": "Leave it uncommitted", "description": "Write the fix to a patch file and touch nothing else"}]},
    {"header": "Fruit", "question": "Which fruits do you like? " + "Think of the ones you would have every morning, before anything else. " * 5, "multiSelect": True, "options": [
        {"label": "Apples", "description": "Crunchy, and they keep for weeks in a cool place, or for months in a cellar that is dry enough"},
        {"label": "Pears", "description": "Soft, best eaten within days"}, {"label": "Plums", "description": "Small, sweet, in season in September"}]}]
tmp = tempfile.mkdtemp(prefix="mute-short.")


def until(fn, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


def shown(sid):
    return "\n".join(line for line in call("GET", f"/api/sessions/{sid}/screen")["lines"] if line.strip())


try:
    spec, out = f"{tmp}/spec.json", f"{tmp}/out"
    with open(spec, "w") as f:
        json.dump({"questions": QUESTIONS}, f)
    open(out, "w").close()
    done = lambda: next((d["done"] for d in map(json.loads, open(out)) if "done" in d), None)  # noqa: E731
    sid = session("short", command=f"{sys.executable} {ROOT}/tests/fake/dialog.py {spec} {out}")
    until(lambda: "esc to cancel" in shown(sid), 10)
    hook(sid, "SessionStart", source="startup")
    hook(sid, "PreToolUse", tool_name="AskUserQuestion", tool_input={"questions": QUESTIONS})
    with sync_playwright() as pw:
        br = launch(pw)
        # What an iPhone's browser leaves the page between its own bars.
        pg = watch(br.new_context(viewport={"width": 390, "height": 656}, has_touch=True, is_mobile=BROWSER != "firefox").new_page())
        pg.add_init_script("""addEventListener('DOMContentLoaded', () => { window.said = [];
            new MutationObserver(() => { const t = document.querySelector('#toast'); if (t?.className && t.textContent) said.push(t.textContent); })
              .observe(document.querySelector('#toast'), { childList: true, attributes: true, characterData: true, subtree: true }); });""")
        pg.goto(f"{BASE}/#/t/{sid}")
        pg.wait_for_selector(".abar button")
        check("the terminal has a few rows left, with neither the question nor an option's number",
              until(lambda: "more lines" in shown(sid) and "Where should" not in shown(sid) and "1." not in shown(sid)), shown(sid))
        before = shown(sid)
        pg.screenshot(path=f"{OUT}/short-asked-{BROWSER}.png")
        pg.tap(".abar button:has-text('Fix on main, no pull')")
        check("a tap answers, and the bar goes on to the next question", until(lambda: pg.locator(".abar", has_text="Which fruits").count() == 1), pg.inner_text(".abar"))
        check("…without a word of trouble", not any("not on screen" in t or "terminal" in t for t in pg.evaluate("said")), pg.evaluate("said"))
        pg.screenshot(path=f"{OUT}/short-second-{BROWSER}.png")
        for label in ("Apples", "Plums"):
            pg.locator(".abar label", has_text=label).tap()
        pg.locator(".abar form button[type=submit], .abar form button:not([type=button])").first.tap()
        check("its boxes: ticked, and on to the review", until(lambda: pg.locator(".abar button", has_text="Submit answers").count() == 1, 8), (pg.inner_text(".abar"), shown(sid)))
        pg.locator(".abar button", has_text="Submit answers").tap()
        check("Submit: every answer is the one picked", until(lambda: done() == ["Fix on main, no pull", "Apples, Plums", "submitted"]), done())
        check("no refusal on the way", not any("not on screen" in t for t in pg.evaluate("said")), pg.evaluate("said"))
        hook(sid, "PostToolUse", tool_name="AskUserQuestion", tool_input={"questions": QUESTIONS}, tool_response={})
        check("the bar goes once Claude has them", until(lambda: pg.locator(".abar").count() == 0), sess(sid)["state"])
        br.close()
finally:
    finish()
