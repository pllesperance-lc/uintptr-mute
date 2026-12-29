"""opencode from the page, wide and on a phone, on the real opencode 2.x with a stand-in model.

    uv run --no-project --with playwright==1.63.0 --with aiohttp python -I tests/opencode_ui.py /tmp/shots [firefox|webkit]

Its own throwaway mute on port 7723 (tests/ocbox.py; not beside opencode_test.py or unlock_test.py).
Started from New session; a permission with what Always would cover, in the Inbox and under the
terminal; two requests at once, where a double tap answers one; its questions one by one, in your
own words, and the review; Stop and the line on a phone. Then with `[opencode] plugin = false`:
read from the terminal, its start-up screen isn't work, a prompt is.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from ocbox import Box, call, idle, needs, one, send, state, until, wait  # noqa: E402  (first: it says where mute is)
from common import U, screen  # noqa: E402
from ui import OUT, PHONE, WIDE, check, launch, watch  # noqa: E402

pc = Box()
try:
    pc.start()
    p = call("POST", "/api/projects", {"name": "Ledger", "repo": str(pc.work)})["id"]
    with sync_playwright() as pw:
        b = launch(pw)
        page = watch(b.new_context(viewport=WIDE).new_page())
        page.goto(f"{U}/#/project/{p}")
        page.locator('[data-act="new-session"]').first.click()
        page.locator("#dlg[open]").wait_for()
        page.click('#dlg .radios label:has([value=opencode])')
        hint = page.locator('#dlg label:has([name=prompt]) small').inner_text()
        check("New session says how each agent reports", "opencode through a plugin" in hint, hint)
        page.screenshot(path=f"{OUT}/oc-new.png")
        page.fill("#dlg [name=name]", "fix the export")
        page.fill("#dlg [name=prompt]", "say hello")
        page.click("#dlg button.primary")
        s = until(lambda: next((s for s in state()["sessions"] if s["hooks"] and s["last_message"]), None), 60)
        check("started with its first prompt, which it answered", s and s["last_message"] == "You said: say hello" and s["name"] == "fix the export", s)
        sid = s["id"]

        # a permission, under its terminal and in the Inbox
        page.goto(f"{U}/#/project/{p}/{sid}")
        send(sid, f"write: {pc.work}/notes.txt")
        needs(sid, "permission")
        bar = page.locator(".abar")
        bar.wait_for()
        page.wait_for_timeout(500)
        page.screenshot(path=f"{OUT}/oc-permission-bar.png")
        check("under its terminal: Allow, Always, Deny", [x.strip() for x in bar.locator('[data-act="answer"]').all_inner_texts()] == ["Allow", "Always", "Deny"]
              and "Always: every edit" in bar.locator(".q").inner_text(), bar.inner_text())
        page.goto(f"{U}/#/inbox/{sid}")
        d = page.locator(".detail")
        d.locator('[data-act="answer"]').first.wait_for()
        check("the Inbox says what Always would cover", "Always allow covers every edit, from now on." in d.inner_text(), d.inner_text())
        page.screenshot(path=f"{OUT}/oc-permission-inbox.png")
        d.locator("form.tell input").fill("not that file")
        d.locator("form.tell button").click()
        check("denied with a word", idle(sid, "Wrote it") and not (pc.work / "notes.txt").exists() and "not that file" in str(pc.asked()[-1]["messages"][-1]), pc.asked()[-1]["messages"][-1])

        # two at once
        made = pc.work / "made"
        page.goto(f"{U}/#/inbox/{sid}")
        send(sid, f"run2: touch {made}")
        needs(sid, "permission")
        page.locator('.detail [data-action="allow"]').wait_for()
        page.locator('.detail [data-action="allow"]').dblclick(delay=30)
        page.wait_for_timeout(120)
        if one(sid)["state"] == "needs":
            page.locator('.detail [data-action="allow"], .abar [data-action="allow"]').first.click()  # a third tap, just as fast
        page.wait_for_timeout(1500)
        s = one(sid)
        check("a double tap on Allow allows one, not the next", made.exists() and s["state"] == "needs" and s["need"]["input"]["command"].endswith("-2")
              and not (pc.work / "made-2").exists(), (s["state"], s["need"]))
        page.goto(f"{U}/#/inbox/{sid}")
        page.locator('.detail [data-action="allow"]').click()
        check("then the next, on its own", idle(sid) and until((pc.work / "made-2").exists, 5))

        # its questions
        page.goto(f"{U}/#/inbox/{sid}")
        send(sid, "ask many")
        needs(sid, "question")
        page.locator(".detail .option").first.wait_for()
        page.wait_for_timeout(800)  # sooner after the last answer, it would be a double tap
        page.screenshot(path=f"{OUT}/oc-question.png")
        page.locator(".detail .option").nth(1).click()
        page.locator(".detail form.multi").wait_for()
        page.locator(".detail form.multi [name=pick]").nth(0).check()
        page.locator(".detail form.multi [name=pick]").nth(2).check()
        page.locator(".detail form.multi button.primary").click()
        page.locator('.detail form[data-form="other"] input').fill("Keep it")
        page.locator('.detail form[data-form="other"] button').click()
        page.locator(".detail .qreview").wait_for()
        page.screenshot(path=f"{OUT}/oc-review.png")
        check("three questions one by one, then their review", page.locator(".detail .qreview > div").all_inner_texts() == ["Colour Blue", "Sizes Small, Large", "Label Keep it"],
              page.locator(".detail .qreview").inner_text())
        page.locator('.detail [data-action="submit"]').click()
        s = idle(sid, "Thanks")
        check("sent", s and all(x in s["last_message"] for x in ("Blue", "Small", "Large", "Keep it")), s and s["last_message"])

        # what the page can't answer: a request with no "always", a question with no words of your own
        def tell(**ev):
            call("POST", f"/api/hook/{sid}", {"mute_agent": "opencode", "session_id": one_cid, **ev})
        one_cid = until(lambda: pc.saved()[sid].get("claude_id"), 5)
        tell(hook_event_name="PermissionRequest", request="per_x", tool_name="Bash", tool_input={"command": "make"}, always=[], **{"in": one_cid})
        page.goto(f"{U}/#/inbox/{sid}")
        page.locator('.detail [data-action="allow"]').wait_for()
        check("no Always where opencode has none", page.locator('.detail [data-action="always"]').count() == 0)
        tell(hook_event_name="Answered", request="per_x", busy=True, reply="once")
        tell(hook_event_name="Question", request="frm_x", **{"in": one_cid}, questions=[
            {"key": "k", "type": "boolean", "header": "", "question": "Go on?", "options": [{"label": "Yes", "value": True}, {"label": "No", "value": False}], "multiSelect": False, "custom": False}])
        page.locator(".detail .option").first.wait_for()
        check("no line for your own words where it takes none", page.locator('.detail form[data-form="other"]').count() == 0 and page.locator(".detail .option").count() == 2)
        tell(hook_event_name="Answered", request="frm_x", busy=False, answer={"k": True})
        page.context.close()

        # a phone
        page = watch(b.new_context(viewport=PHONE, has_touch=True, **({} if ui.BROWSER == "firefox" else {"is_mobile": True})).new_page())
        page.goto(f"{U}/#/t/{sid}")
        line = page.locator(".tellbar textarea")
        line.wait_for()
        line.fill("slow")
        page.locator(".tellbar .btn.small", has_text="Send").click()
        check("phone: told something", wait(sid, lambda s: s["state"] == "working", 8), one(sid))
        stop = page.locator('.tkeys [data-act="stop"]')
        stop.wait_for(timeout=5000)
        page.wait_for_timeout(1200)
        page.screenshot(path=f"{OUT}/oc-phone-working.png")
        stop.click()
        check("phone: then stopped", wait(sid, lambda s: s["state"] == "done", 5) is not None, one(sid)["state"])
        send(sid, f"sub: run: touch {pc.work}/from-sub")
        needs(sid, "permission")
        page.locator('.abar [data-action="allow"]').wait_for()
        page.wait_for_timeout(800)
        page.screenshot(path=f"{OUT}/oc-phone-permission.png")
        page.locator('.abar [data-action="allow"]').click()
        check("phone: a subagent's permission is allowed", until((pc.work / "from-sub").exists, 10), screen(sid))
        page.context.close()

        # Read from the terminal, with the page there: opencode's start-up screen, and xterm.js
        # answering what it asks the terminal, must not read as work; a prompt typed must.
        pc.close()
        pc = Box(plugin=False)
        pc.start()
        sid = call("POST", "/api/sessions", {"name": "plain", "cwd": str(pc.work), "agent": "opencode"})["id"]
        page = watch(b.new_context(viewport=WIDE).new_page())
        page.goto(f"{U}/#/t/{sid}")
        wait(sid, lambda s: s["fg"] == "opencode")
        worked = wait(sid, lambda s: s["state"] == "working", 14)
        check("without the plugin: its start-up isn't work", not worked and not one(sid)["hooks"], worked)
        page.click(".tslot")
        page.keyboard.type("slow")
        page.keyboard.press("Enter")
        check("its title without opencode's initials", wait(sid, lambda s: s["title"] == "A made-up title", 10), one(sid)["title"])
        check("a prompt typed there is", wait(sid, lambda s: s["state"] == "working", 10), one(sid))
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)
        page.keyboard.press("Escape")
        check("and your turn once it is quiet", wait(sid, lambda s: s["state"] == "done" and not s["seen"], 20), one(sid))
        b.close()
finally:
    try:
        pc.close()
    finally:
        ui.finish()
