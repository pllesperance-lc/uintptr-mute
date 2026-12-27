"""One session on a wide screen and on a phone (asked for on 2026-12-27: scrolling up on the phone showed scraps).
What was drawn at the wide screen's width reads whole on the phone, each line wrapped, not in scraps of
a letter a line; the size is the one of the page someone is at, and updates leave it alone: the program
isn't made to draw again; the other page follows, and takes its size back once clicked. On the throwaway
mute (tests/test-server, port 7710); not beside settings_ui.py, whose text sizes are every page's.

    uv run --no-project --with playwright==1.63.0 python -I tests/widths_ui.py /tmp/shots [firefox|webkit]
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from playwright.sync_api import sync_playwright

from ui import BASE, OUT, PHONE, WIDE, call, check, finish, launch, project, screen, session, watch

WORDS = ("Lighthouses have guided sailors for over two thousand years since the ancient Pharos of Alexandria flared above "
         "the coast").split()
# Draws as Claude Code does: each word put at its column, not after the one before. Then a count of
# its drawings, one more for each new size.
DRAWS = r'''
import fcntl, os, signal, struct, sys, termios
def size():
    return struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8))[:2]
def line(tag):
    at, out = 1, ""
    for w in [tag, *WORDS]:
        out += f"\x1b[{at}G{w}"
        at += len(w) + 1
    return out + "\r\n"
def out(s):
    os.write(1, s.encode())
last, n = None, 0
def draw(*_):
    global last, n
    if size() == last:
        return
    last, n = size(), n + 1
    if n == 2:  # the page's size, after the one it started with
        out("".join(line(f"L{i}") for i in range(80)))
    out(f"DRAWN {n} AT {last[1]}x{last[0]}\r\n")
signal.signal(signal.SIGWINCH, draw)
draw()
while True:
    signal.pause()
'''.replace("WORDS", repr(WORDS))
with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
    f.write(DRAWS)


def until(fn, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


def drawn():
    return screen(sid).rpartition("DRAWN")[2]


def size():
    return call("GET", f"/api/sessions/{sid}/screen")["size"]


def has(page):
    """The size of the page's terminal."""
    return page.evaluate("s => { const t = terms.get(s)?.term; return t ? [t.cols, t.rows] : null; }", sid)


def fits(page):
    """The size its place on the page has room for."""
    return page.evaluate("s => { const d = terms.get(s).fit.proposeDimensions(); return [d.cols, d.rows]; }", sid)


def text(page):
    """Its lines, the wrapped ones put together again."""
    return page.evaluate("""s => { const b = terms.get(s).term.buffer.active, out = [];
        for (let i = 0; i < b.length; i++) { const l = b.getLine(i), x = l.translateToString();
          if (l.isWrapped) out[out.length - 1] += x; else out.push(x); }
        return out.map(x => x.trimEnd()); }""", sid)


def settled(page):
    return until(lambda: has(page) == size() == fits(page))


def updates(n):
    """The snapshots a page gets while its agent works: each renders it again."""
    for i in range(n):
        call("PATCH", f"/api/sessions/{sid}", {"color": f"#{i % 10}00000"})
        time.sleep(0.4)


try:
    pid = project("Widths")
    sid = session("w-draws", project=pid, command=f"python3 -I {f.name}")
    with sync_playwright() as pw:
        br = launch(pw)
        wide = watch(br.new_context(viewport=WIDE).new_page())
        wide.goto(f"{BASE}/#/project/{pid}/{sid}")
        check("the wide page sets its size", until(lambda: "DRAWN2" in screen(sid)) and settled(wide), [size(), screen(sid)[-80:]])
        cols = size()[0]
        want = [f"L{i} {' '.join(WORDS)}" for i in range(80)]
        check("wide enough for its lines", cols > len(want[0]), cols)

        pg = watch(br.new_context(viewport=PHONE, has_touch=True, is_mobile="firefox" not in sys.argv).new_page())
        pg.goto(f"{BASE}/#/t/{sid}")
        pg.wait_for_selector(".tpane .xterm")
        check("opened on a phone, the terminal is the phone's size", settled(pg) and size()[0] < 70, [size(), has(pg), fits(pg)])
        check("what was drawn wide reads whole there, wrapped", until(lambda: [x for x in text(pg) if x.startswith("L")] == want),
              [x for x in text(pg) if x][:6])
        pg.evaluate("s => terms.get(s).term.scrollToTop()", sid)
        time.sleep(0.4)
        pg.screenshot(path=f"{OUT}/widths-phone.png")
        check("the wide page follows", until(lambda: has(wide) == size()), [has(wide), size()])
        wide.screenshot(path=f"{OUT}/widths-followed.png")

        n = drawn()
        updates(4)
        check("updates with both open leave the size alone", drawn() == n and size() == has(pg) == fits(pg), [n, drawn(), size()])
        wide.set_viewport_size({"width": 1300, "height": 800})
        updates(1)
        check("…and so does the other page's window", drawn() == n, [n, drawn()])
        pg.set_viewport_size({"width": 390, "height": 700})
        check("this page's own changes it", until(lambda: drawn() != n) and settled(pg), [n, drawn()])

        wide.locator(".tpane").click()
        check("a click takes it back to the wide page", settled(wide) and size()[0] > 100, [size(), fits(wide)])
        check("…its text whole", [x for x in text(wide) if x.startswith("L")] == want, [x for x in text(wide) if x][:4])
        check("the phone's follows, cut at its edge", until(lambda: has(pg) == size())
              and pg.evaluate("document.documentElement.scrollWidth <= innerWidth"), has(pg))
        n = drawn()
        updates(3)
        check("updates leave it there", drawn() == n, [n, drawn()])
        pg.locator(".tellbar textarea, .tkeys button").first.focus()
        pg.evaluate("dispatchEvent(new PointerEvent('pointerdown'))")
        check("a tap takes it to the phone", settled(pg) and size()[0] < 70, [size(), fits(pg)])

        wide.reload()
        check("a page that opens takes it", settled(wide) and size()[0] > 100, [size(), has(wide)])
        check("…and has the text whole, through every size it was written at", until(lambda: [x for x in text(wide) if x.startswith("L")] == want),
              [x for x in text(wide) if x][:6])
        br.close()
finally:
    os.unlink(f.name)
    finish()
