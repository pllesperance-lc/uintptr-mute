"""For opencode_test.py and opencode_ui.py: a throwaway mute (port 7723) on a made-up computer
(tests/reboot.py) with the real opencode 2.x, whose settings, conversations and background server
are that computer's own (its server on port 7794, not yours; another computer's on 7796), and whose model is a stand-in
(tests/fake/llm.py, port 7795): nothing of your opencode is used, and no model is called."""
import json
import shutil
import subprocess
import sys

from reboot import FAKE, Computer, call, give, state, until  # noqa: F401

SERVICE, FAR_SERVICE, MODEL = 7794, 7796, 7795


class Box(Computer):
    def __init__(self, plugin=True):
        exe = shutil.which("opencode")
        version = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.split()[-1].lstrip("v") if exe else ""
        if not version.startswith("2."):
            sys.exit(f"this needs opencode 2.x (found {version or 'none'})")
        super().__init__()
        self.exe = exe
        self.env = {"XDG_RUNTIME_DIR": str(self.tmp / "run"), "OPENCODE_DISABLE_AUTOUPDATE": "1", "OPENCODE_DISABLE_MODELS_FETCH": "1"}
        (self.tmp / "run").mkdir(mode=0o700)
        self.opencode(self.home, SERVICE)
        if not plugin:
            with (self.tmp / "config.toml").open("a") as f:
                f.write("[opencode]\nplugin = false\n")
        self.said = self.tmp / "llm.log"
        self.model = subprocess.Popen([sys.executable, "-I", str(FAKE / "llm.py"), str(MODEL), str(self.said)])

    def opencode(self, home, port):
        """opencode set up in a home folder: its model, what it asks for, its server's port, and a
        plugin the person has, which must still load."""
        (home / ".local/bin/opencode").symlink_to(self.exe)
        conf = home / ".config/opencode"
        (conf / "mine").mkdir(parents=True)
        ask = [{"action": a, "resource": "*", "effect": "ask"} for a in ("shell", "edit")]
        (conf / "opencode.json").write_text(json.dumps({
            "model": "fake/scripted", "small_model": "fake/scripted", "permissions": ask,
            "providers": {"fake": {"name": "Fake", "package": "@opencode/ai/providers/openai-compatible",
                                   "settings": {"baseURL": f"http://127.0.0.1:{MODEL}/v1", "apiKey": "none"},
                                   "models": {"scripted": {"name": "Scripted"}}}}}))
        (conf / "service.json").write_text(json.dumps({"port": port, "password": "made-up"}))
        (conf / "mine/package.json").write_text('{"name": "mine", "type": "module", "exports": {"./tui": "./tui.js"}}')
        (conf / "mine/tui.js").write_text('import { writeFileSync } from "fs"\n'
                                          f'export default {{ id: "mine", setup() {{ writeFileSync({json.dumps(str(home / "mine-loaded"))}, "yes") }} }}\n')
        (conf / "cli.json").write_text('{\n  // a comment\n  "plugins": ["./mine",],\n}\n')

    def asked(self):
        """What the stand-in model was sent, and "cut off" where it was interrupted."""
        return [json.loads(ln) for ln in self.said.read_text().splitlines()]

    def close(self):
        super().close()
        self.model.terminate()


def one(sid):
    return next((s for s in state()["sessions"] if s["id"] == sid), None)


def wait(sid, pred, timeout=30):
    """The session once `pred` is true of it, or None."""
    def look():
        s = one(sid)
        return s if s and pred(s) else None
    return until(look, timeout)


def needs(sid, kind, not_request=""):
    return wait(sid, lambda s: s["state"] == "needs" and s["need"]["kind"] == kind and s["need"].get("request") != not_request)


def idle(sid, last=None):
    """Its turn is over (with these last words)."""
    return wait(sid, lambda s: s["state"] in ("done", "idle") and (last is None or last in s["last_message"]))


def send(sid, text):
    return call("POST", f"/api/sessions/{sid}/send", {"text": text})


def answer(sid, **body):
    return call("POST", f"/api/sessions/{sid}/answer", body)
