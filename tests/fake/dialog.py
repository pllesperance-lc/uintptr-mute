"""A stand-in for Claude Code's prompts (AskUserQuestion, a permission), as 2.1.358 draws them on
the terminal it has: whole when there is room, else scrolled to the option under the cursor, with
"↑ 10 more lines · +3 more options" under it; all of it again at each new size. Its keys are
Claude's. No Claude needed.

    python3 dialog.py SPEC.json OUT     # SPEC: {"questions": […]} or {"permission": [command, choices]},
                                        # and "foot" for another last line

OUT gets a line of JSON for each key it is sent, and {"done": answers} at the end."""
import json
import os
import re
import select
import signal
import sys
import termios
import textwrap
import tty

spec, out = json.load(open(sys.argv[1])), open(sys.argv[2], "a", buffering=1)
questions = spec.get("questions") or []
at, cursor, boxes, answers = 0, 0, set(), []
FOOT = "  enter to select · esc to cancel"


def wrapped(text, first, rest, cols):
    return textwrap.wrap(text, cols - 1, initial_indent=first, subsequent_indent=rest)


def dialog(cols):
    """(the lines above the options, each option's lines, what is after them, the last line)"""
    if "permission" in spec:
        command, choices = spec["permission"]
        dash = "╌" * cols
        head = ["─" * cols, " Bash command", dash, *wrapped(command, " │ ", " │  ", cols), dash, " Do you want to proceed?"]
        return head, [wrapped(c, f" {'❯' if i == cursor else ' '} {i + 1}. ", "      ", cols) for i, c in enumerate(choices)], [], " tab to amend · esc to cancel"
    if at == len(questions):
        head = ["─" * cols, "  Review your answers", "", *(f"  {q['header']}:  {a}" for q, a in zip(questions, answers)), ""]
        return head, [["  ❯ 1. Submit answers"], ["    2. Cancel"]], [], FOOT
    q = questions[at]
    many = q.get("multiSelect")
    head = ["─" * cols, "  Ask · " + q["header"], "", *wrapped(q["question"], "  │ ", "  │ ", cols), ""]
    options = []
    for i, o in enumerate([*q["options"], {"label": "Type something else"}]):
        box = f"[{'✔' if i in boxes else ' '}] " if many else ""
        options.append(wrapped(o["label"], f"  {'❯' if i == cursor else ' '} {i + 1}. {box}", "       ", cols)
                       + (wrapped(o["description"], "       ", "       ", cols) if o.get("description") else []))
    end = [f"  {'❯' if cursor == len(options) else ' '}    {'Submit' if len(questions) == 1 else 'Next'}"] if many else []
    return head, options, end, "  space to toggle · esc to cancel" if many else FOOT


def draw(*_):
    cols, rows = os.get_terminal_size()
    if answers and answers[-1] == "done":
        lines = ["The end."]
    else:
        head, options, end, foot = dialog(cols)
        foot = wrapped(spec.get("foot", foot).strip(), " ", " ", cols)
        whole = head + sum(options, []) + end
        talk = ["● Here is what I found before asking:", "  1. Yes, and always the wrong list", "─" * cols, "  4. No, not this one either"]
        if len(whole) + len(foot) + 1 < rows:
            lines = (talk + whole)[-(rows - len(foot) - 1):] + foot
        else:
            upto = head + sum(options[:cursor + 1], [])
            shown = (upto + end)[-max(1, rows - len(foot) - 2):]
            hidden = len(options) - cursor - 1
            lines = shown + [f" ↑ {len(upto + end) - len(shown)} more lines" + (f" · +{hidden} more options" if hidden else ""), *foot]
    clear = "\x1b[H" + "\x1b[2K\x1b[1B" * rows + "\x1b[H"
    sys.stdout.write(clear + "\r\n".join(line[:cols] for line in lines) + "\r\n")
    sys.stdout.flush()


def answered(what):
    global at, cursor, boxes
    answers.append(what)
    at, cursor, boxes = at + 1, 0, set()
    if "permission" in spec or at > len(questions) or (at == len(questions) and len(questions) == 1):
        finish()


def finish():
    out.write(json.dumps({"done": answers[:]}) + "\n")
    answers.append("done")


def key(k):
    global cursor
    out.write(json.dumps({"key": k}) + "\n")
    if answers and answers[-1] == "done":
        return
    if k == "\x1b":
        answers.append("dismissed")
        finish()
    elif "permission" in spec:
        if k.isdigit() and 0 < int(k) <= len(spec["permission"][1]):
            answered(spec["permission"][1][int(k) - 1])
    elif at == len(questions):
        if k in "12\r":
            answered("cancelled" if k == "2" else "submitted")
    else:
        q = questions[at]
        n = len(q["options"])
        if k == "\x1b[B":
            cursor = min(cursor + 1, n + 1 if q.get("multiSelect") else n)
        elif k == "\x1b[A":
            cursor = max(cursor - 1, 0)
        elif q.get("multiSelect"):
            if k.isdigit() and 0 < int(k) <= n:
                boxes.symmetric_difference_update({int(k) - 1})
            elif k == "\r" and cursor == n + 1:
                answered(", ".join(q["options"][i]["label"] for i in sorted(boxes)))
        elif k.isdigit() and 0 < int(k) <= n:
            answered(q["options"][int(k) - 1]["label"])


signal.signal(signal.SIGWINCH, draw)
before = termios.tcgetattr(0)
tty.setraw(0)
try:
    draw()
    while True:
        if select.select([0], [], [], 0.2)[0]:
            for k in re.findall(r"\x1b\[[AB]|[\s\S]", os.read(0, 1024).decode("utf-8", "replace")):
                key(k)
            draw()
finally:
    termios.tcsetattr(0, termios.TCSADRAIN, before)
