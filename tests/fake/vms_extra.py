"""A stand-in for the program [plugins.vms] `extra` names, for the VMs plugin's tests: two Macs,
one with two VMs and one that does not answer, and what alice's Google Cloud VM measures of
itself, now rather than minutes ago. FAKE_EXTRA_LOG gets a line when it starts and one when it is
told to stop; FAKE_EXTRA_DIE=1 has it die at its first poll, and FAKE_EXTRA_BAD=1 say what the
feed cannot read after its first answer."""
import json
import math
import os
import sys
import time


def log(line: str) -> None:
    if os.environ.get("FAKE_EXTRA_LOG"):
        with open(os.environ["FAKE_EXTRA_LOG"], "a") as f:
            f.write(line + "\n")


def wave(base: float, swing: float, phase: float, minutes: int = 60) -> list[tuple[float, float]]:
    end = time.time() // 60 * 60
    return [(end - 60 * i, base + swing * math.sin(i / 6 + phase)) for i in range(minutes - 1, -1, -1)]


log("started")
for line in sys.stdin:
    poll, now = json.loads(line), time.time()
    if os.environ.get("FAKE_EXTRA_DIE"):
        sys.exit(3)
    print("not JSON: left out", flush=True)
    print(json.dumps({
        "macs": [{"label": "bender", "asked": now}, {"label": "max", "note": "utm:max: no answer within 30s: is the Mac asleep?"}],
        "vms": [
            {"name": "hlk-win11-arm64", "mac": "bender", "started": now - 23 * 60, "platform": "Windows", "os": "Windows", "arch": "arm64",
             "cpus": 2, "memory_gib": 8, "cpu": wave(.3, .25, 1, 23), "mem": wave(.4, .05, 2, 23), "pressure": "warn"},
            {"name": "mac26-arm64-rc1-dave-0a1b", "mac": "bender", "owner": "dave-0a1b", "started": now - 3 * 3600, "platform": "macOS",
             "os": "macOS 26", "arch": "arm64", "cpus": 4, "memory_gib": 8, "cpu": wave(.2, .1, 0), "mem": wave(.5, .05, 1)},
            {"name": "ventura-stopped", "mac": "bender", "status": "TERMINATED", "platform": "macOS", "os": "macOS 13"},
        ],
        "about": {vm["id"]: {"live": True, "cpu": wave(.05, .03, 0), "mem": wave(.33, .02, 1), "sensor_cpu": wave(.02, .015, 2, 30),
                             "sensor_rss": 96 * 2**20, "notes": f"upgrade since {time.strftime('%H:%M', time.localtime(now - 300))}, 2 kernel warnings",
                             "name": "not its to say"}
                  for vm in poll["vms"] if vm["running"] and vm["labels"].get("purpose") == "sensor-test"},
        "footnotes": ["A Mac's VMs: made up."],
    }), flush=True)
    if os.environ.get("FAKE_EXTRA_BAD"):
        print(json.dumps({"vms": [{"name": "bad", "cpu": [[now, math.nan]]}]}), flush=True)
log("stopped")
