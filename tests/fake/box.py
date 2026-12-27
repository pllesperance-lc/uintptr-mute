"""An agent with Claude Code's box, for tests/stop_test.py and tests/phone_ui.py: works on the prompt in
the file named first until Esc, then says Interrupt through the real hook and, as Claude does when it had
said nothing yet, puts the prompt back in its box. What it is sent shows as SENT:<text>, a line break as |.

As Claude Code 2.1.358 does (measured on 2026-12-27): the box wraps at the terminal's width; a paste of
more than 3 lines or 800 characters shows as [Pasted text #1 +5 lines], and has tags around it in the
hook's prompt; a picture's path pasted alone becomes [Image #1]; Ctrl+U clears a row of the box, or joins
an empty one to the row above, and a placeholder goes at once; Ctrl+S stashes the box, which comes back
once a message is sent, and does nothing to an empty one.

Second and after: `keys` shows the keys it gets; `turns` works on each message it is sent, as a real one
(until Esc, or Ctrl+D: it ends the turn); `late` draws the prompt it gives back 0.6 s after the hook;
`asks` starts with a permission to give: 2 denies it, which ends the turn."""
import json
import os
import re
import select
import subprocess
import sys
import textwrap
import time
import tty

prompt = open(sys.argv[1]).read()
keys, turns, late, asks = (x in sys.argv[2:] for x in ("keys", "turns", "late", "asks"))
box, stash, sent, pastes, working = [], [], [], 0, True  # box: single characters, and (label, text) for what shows as a label


def hook(name, **ev):
    subprocess.run([os.environ["MUTE_BIN"] + "/mute-hook"], check=False, timeout=5, input=json.dumps(
        {"session_id": "box", "transcript_path": "/nonexistent", "hook_event_name": name, **ev}).encode())


def given(items):  # the hook's prompt
    return "".join(x if isinstance(x, str) else x[0] if x[0].startswith("[Image") else
                   f'\n\n<pasted_content id="00ff">\n{x[1]}\n</pasted_content id="00ff">\n' for x in items).strip(" ")


def pasted(text):
    global pastes
    if re.fullmatch(r"\S+\.(png|jpe?g)", text.strip()):
        return [(f"[Image #{sum(1 for x in box if not isinstance(x, str)) + 1}]", text.strip())]
    if text.count("\n") > 2 or len(text) > 800:
        pastes += 1
        return [(f"[Pasted text #{pastes}{f' +{n} lines' if (n := text.count(chr(10))) else ''}]", text)]
    return list(text)


def rows():
    """The box as it shows: each row the items on it, a line break the last of its own."""
    wide, out, row, at = os.get_terminal_size().columns - 4, [], [], 0
    for x in box:
        n = 1 if isinstance(x, str) else len(x[0])
        if at + n > wide and x != "\n":
            out.append(row)
            row, at = [], 0
        row.append(x)
        at += n
        if x == "\n":
            out.append(row)
            row, at = [], 0
    return [*out, row]


def draw():
    cols, high = os.get_terminal_size()
    rule = "─" * cols
    said = [line for x in sent[-12:] for line in textwrap.wrap(x, cols - 1)]
    written = ["".join(x if isinstance(x, str) else x[0] for x in r).rstrip("\n") for r in rows()]
    lines = [*said, rule, *(("❯ " if not i else "  ") + r for i, r in enumerate(written)), rule, "  a status line"]
    if asks:
        lines = ["Bash command", "  make clean", "Do you want to proceed?", "❯ 1. Yes", "  2. No", "Esc to cancel"]
    print("\x1b[2J\x1b[H" + "\r\n".join(lines[-(high - 1):]), end="", flush=True)


tty.setraw(0)
print("\x1b[?2004h", end="")
hook("SessionStart", source="startup")
hook("UserPromptSubmit", prompt=given(pasted(prompt)))
last = pasted(prompt)
if asks:
    hook("PreToolUse", tool_name="Bash", tool_input={"command": "make clean"})
    time.sleep(1)  # for a message to be queued
    hook("PermissionRequest", tool_name="Bash", tool_input={"command": "make clean"})
draw()
while data := os.read(0, 65536):
    while select.select([0], [], [], 0.03)[0]:  # dtach hands over a few bytes at a time
        data += os.read(0, 65536)
    for key in re.findall(r"\x1b\[200~.*?\x1b\[201~|\x1b[\[O][A-D]|[\x1b\x15\x13\x04\r\t\x03]|[^\x1b\x15\x13\x04\r\t\x03]", data.decode(), re.S):
        if keys:
            sent.append("KEY:" + repr(key))
        if asks:
            if key == "2":
                asks = working = False
                hook("Interrupt", source="user", reason="permission_denied", via="terminal")
        elif key == "\x1b" and (working or not turns):
            hook("Interrupt", source="user", reason="stop", via="terminal")
            working = False
            if late:
                time.sleep(0.6)
            box = list(last)
        elif key == "\x15" and box:
            r = rows()
            if r[-1]:
                del box[-len(r[-1]):]
            else:
                box.pop()  # the line break above
        elif key == "\x13" and box:
            box, stash = [], box
        elif key == "\x04" and working:
            working = False
            hook("Stop", last_assistant_message="Done.", session_crons=[], background_tasks=[])
        elif key == "\r":
            sent.append("SENT:" + "".join(x if isinstance(x, str) else x[1] for x in box).strip(" ").replace("\n", "|"))
            last, box, stash = box, stash, []
            if turns:
                working = True
                hook("UserPromptSubmit", prompt=given(last))
        elif key.startswith("\x1b[200~"):
            box += pasted(key[6:-6])
        elif len(key) == 1 and key.isprintable():
            box.append(key)
    draw()
