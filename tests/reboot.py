"""For unlock_test.py and unlock_ui.py: a throwaway mute (port 7723) on a made-up computer that can
be restarted, with a home folder of its own whose login profile runs `ubw auth` (tests/fake/ubw), as
the user's does, and a Claude that only reports it started (tests/fake/hooked)."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PORT = 7723
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, call  # noqa: E402

FAKE = ROOT / "tests" / "fake"
PROFILE = """PATH=/usr/bin:/bin:$HOME/.local/bin
PS1='$ '
sleep 60 & disown  # something left running by the profile must not look like the shell being busy
command -v ubw >/dev/null && { ubw auth || echo NO-UBW; }
sleep 0.4
"""


def up():
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2).read()
        return True
    except OSError:
        return False


def until(pred, timeout=30, every=0.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        got = pred()
        if got:
            return got
        time.sleep(every)
    return None


class Computer:
    def __init__(self):
        if up():
            sys.exit(f"something already listens on {PORT}")
        self.tmp = Path(tempfile.mkdtemp(prefix="mute-ub.", dir="/tmp"))  # short: dtach sockets live in it
        self.home, self.far, self.state, self.work = (self.tmp / d for d in ("home", "far", "state", "work"))
        self.work.mkdir()
        self.proc = None
        self.env = {}  # more of its environment
        for h in (self.home, self.far):
            (h / ".local/bin").mkdir(parents=True)
            (h / ".ubw").mkdir()
            (h / ".bash_profile").write_text(PROFILE)
            (h / ".local/bin/claude").symlink_to(FAKE / "hooked" / "claude")
        # The other computer, whose key is in this one's ubw.
        ssh = self.tmp / "ssh"
        ssh.write_text(f"#!/bin/sh\n[ ! -e '{self.home}/.local/bin/ubw' ] || [ -e '{self.home}/.ubw/unlocked' ] || "
                       "{ echo 'box: Permission denied (publickey,password).' >&2; exit 255; }\n"
                       f"FAKE_SSH_HOME='{self.far}' exec '{FAKE}/ssh' \"$@\"\n")
        ssh.chmod(0o755)
        (self.tmp / "config.toml").write_text(
            f'[projects]\ndefault_folder = "{self.work}"\n'
            f'[remote]\nssh = "{ssh}"\ndir = ".mute-far"\nclaude_version = "none"\npython = "managed"\n')

    def ubw(self, home=None, installed=True, email=True, raw=False):
        """ubw on that computer, as it is before anybody unlocks it."""
        home = home or self.home
        shutil.rmtree(home / ".ubw")
        (home / ".ubw").mkdir()
        (home / ".local/bin/ubw").unlink(missing_ok=True)
        if installed:
            (home / ".local/bin/ubw").symlink_to(FAKE / "ubw" / "ubw")
        for name, on in (("email", email), ("raw", raw)):
            if on:
                (home / ".ubw" / name).touch()

    def tries(self, home=None):
        f = (home or self.home) / ".ubw/tries"
        return f.read_text().split("\n")[:-1] if f.exists() else []

    def conversation(self, cid, home=None):
        folder = (home / ".mute-far/claude" if home else self.home / ".claude") / "projects/-work"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{cid}.jsonl").write_text(
            json.dumps({"type": "user", "cwd": str(self.work), "sessionId": cid, "message": {"role": "user", "content": f"about {cid[:4]}"}}) + "\n"
            + json.dumps({"type": "last-prompt", "lastPrompt": f"about {cid[:4]}", "sessionId": cid}) + "\n")

    def start(self):
        uv = shutil.which("uv")
        cache = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
        python = subprocess.run([uv, "python", "dir"], capture_output=True, text=True, check=True).stdout.strip()
        env = {"HOME": str(self.home), "PATH": f"{self.home}/.local/bin:/usr/local/bin:/usr/bin:/bin", "SHELL": "/bin/bash", "LANG": "C.UTF-8",
               "USER": os.environ.get("USER", ""), "UV_CACHE_DIR": cache, "UV_PYTHON_INSTALL_DIR": python, **self.env}
        self.proc = subprocess.Popen([uv, "run", "--quiet", "--script", str(ROOT / "server.py"), "--port", str(PORT), "--state", str(self.state),
                                      "--config", str(self.tmp / "config.toml"), "--log", str(self.tmp / "mute.log")],
                                     stdout=subprocess.DEVNULL, stderr=(self.tmp / "stderr").open("a"), start_new_session=True, env=env)
        if not until(up, 60):
            sys.exit(f"mute did not start; see {self.tmp}/stderr")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()  # uv, which passes it on to server.py
            self.proc.wait(timeout=30)
            until(lambda: not up(), 10)

    def pids(self):
        """Every process of this made-up computer (and of the other one), by the paths they name or
        the home they have."""
        found = []
        for p in Path("/proc").iterdir() if Path("/proc").is_dir() else []:
            try:
                if p.name.isdigit() and int(p.name) != os.getpid() and p.stat().st_uid == os.getuid() \
                        and f"HOME={self.tmp}/".encode() in (p / "environ").read_bytes():
                    found.append(int(p.name))
            except OSError:
                pass
        return found

    def die(self):
        """Everything on it stops, but for this mute."""
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for pid in self.pids():
                try:
                    os.kill(pid, sig)
                except OSError:
                    pass
            time.sleep(0.5)

    def reboot(self):
        self.stop()
        self.die()
        self.start()

    def saved(self):
        f = self.state / "sessions.json"  # not there for the first second
        return json.loads(f.read_text()) if f.exists() else {}

    def log(self):
        return (self.tmp / "mute.log").read_text()

    def close(self):
        self.stop()
        self.die()
        if self.pids():
            print("still running:", self.pids())
        elif str(self.tmp).startswith("/tmp/mute-ub."):
            shutil.rmtree(self.tmp, ignore_errors=True)


def state():
    return call("GET", "/api/state")


def sessions():
    return {s["name"]: s for s in state()["sessions"]}


def give(sid, text, enter=True):
    """Typed in the session's terminal, as the page does: over its socket, with Enter."""
    import asyncio

    import aiohttp

    async def go():
        async with aiohttp.ClientSession() as h, h.ws_connect(f"{os.environ['MUTE_TEST_URL']}/ws/term/{sid}?sizes=1") as ws:
            await ws.send_bytes(text.encode() + (b"\r" if enter else b""))
            await asyncio.sleep(0.3)
    asyncio.run(go())
