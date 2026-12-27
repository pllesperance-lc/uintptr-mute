"""The page while sessions wait for ubw after a restart of the computer.

    uv run --no-project --with playwright==1.63.0 --with aiohttp python -I tests/unlock_ui.py /tmp/shots [firefox|webkit]

Its own throwaway mute on port 7723, on tests/reboot.py's made-up computer: the line under the top
bar on a wide screen and a phone, on every page; Unlock opens a terminal, where the password typed
brings the others back and the line goes; Bring back anyway asks first.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from reboot import Computer, sessions, state, until  # noqa: E402
from common import U, call  # noqa: E402
from ui import OUT, PHONE, WIDE, check, launch, watch  # noqa: E402

IDS = {n: f"{x * 8}-0000-4000-8000-000000000000" for n, x in (("release notes", "a"), ("collector", "b"))}
pc = Computer()
try:
    pc.ubw(installed=False)
    for cid in IDS.values():
        pc.conversation(cid)
    pc.start()
    p = call("POST", "/api/projects", {"name": "Ledger", "repo": str(pc.work)})["id"]
    for name, cid in IDS.items():
        call("POST", "/api/sessions", {"name": name, "resume": cid, "project": p})
    call("POST", "/api/sessions", {"name": "", "cwd": str(pc.work), "project": p})
    until(lambda: sum(s["agent"] == "claude" for s in sessions().values()) == 2, 20)
    time.sleep(1.5)
    with sync_playwright() as pw:
        b = launch(pw)
        for size, kind in ((WIDE, "wide"), (PHONE, "phone")):
            pc.ubw()
            pc.reboot()
            until(lambda: state().get("held"), 10)
            page = watch(b.new_context(viewport=size, has_touch=kind == "phone").new_page())
            page.goto(U + "/")
            bar = page.locator("#held .heldrow")
            bar.wait_for()
            check(f"{kind}: the line says how many wait, and for what", bar.locator(".what").inner_text() == "3 sessions wait for ubw", bar.locator(".what").inner_text())
            for h in ("#/projects", f"#/project/{p}", "#/inbox"):
                page.goto(U + "/" + h)
                page.wait_for_timeout(200)
                box = bar.bounding_box()
                check(f"{kind}: on {h.split('/')[1]} too, in one line, within the screen", bar.is_visible() and box["height"] < 60 and box["x"] + box["width"] <= size["width"] + 1
                      and page.evaluate("document.documentElement.scrollWidth <= innerWidth"), box)
            page.screenshot(path=f"{OUT}/held-{kind}.png")
            page.click('#held [data-act="held-now"]')
            page.locator("#dlg[open]").wait_for()
            page.screenshot(path=f"{OUT}/held-anyway-{kind}.png")
            page.click('#dlg button[value="no"]')
            page.wait_for_timeout(300)
            check(f"{kind}: Bring back anyway asks first", not sessions() and state()["held"]["count"] == 3)
            page.click('#held [data-act="held-unlock"]')
            page.locator(".tslot .xterm-helper-textarea").wait_for(state="attached")
            until(lambda: "someone@" in page.evaluate("() => { const t = terms.get(activeTerm); const b = t.term.buffer.active; let s = ''; for (let i = 0; i < b.length; i++) s += b.getLine(i).translateToString(true); return s; }"), 10)
            until(lambda: "more" in bar.locator(".what").inner_text(), 5)
            check(f"{kind}: Unlock opens a terminal that asks the password, and the line says so",
                  "2 more sessions wait for ubw: type its password in this terminal" == bar.locator(".what").inner_text() and not page.locator('#held [data-act="held-unlock"]').count(),
                  bar.locator(".what").inner_text())
            page.screenshot(path=f"{OUT}/held-asking-{kind}.png")
            page.click(".tslot .xterm-screen")
            page.keyboard.type("hunter2")
            page.keyboard.press("Enter")
            back = until(lambda: not page.locator("#held").is_visible() and len(sessions()) == 3 and sum(s["agent"] == "claude" for s in sessions().values()) == 2, 20)
            check(f"{kind}: given, the line goes and every session is back", back, list(sessions()))
            check(f"{kind}: only the password reached ubw", pc.tries() == ["hunter2"], pc.tries())
            page.wait_for_timeout(500)
            page.screenshot(path=f"{OUT}/held-back-{kind}.png")
            page.context.close()
            time.sleep(1.2)
        b.close()
    check("no script error", not ui.errors, ui.errors)
except Exception as e:  # noqa: BLE001 - said, and counted
    import traceback
    traceback.print_exc()
    check(f"the test ran to its end ({type(e).__name__})", False)
finally:
    pc.close()
print("ALL OK" if not ui.fails else f"{len(ui.fails)} failed: {ui.fails}")
sys.exit(1 if ui.fails else 0)
