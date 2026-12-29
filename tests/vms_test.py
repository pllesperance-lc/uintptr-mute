"""The VMs plugin's feed (plugins/vms/feed.py, gce.py) on tests/fake/google.py, tests/fake/bin/gcloud
and tests/fake/vms_extra.py, without a mute: what it says of each VM, prices, an expired token,
Google failing, the extra program dying or missing, and stopping. Port 7796.

    python3 tests/vms_test.py
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins/vms"))
import gce  # noqa: E402

PORT = 7796
GOOGLE = f"http://127.0.0.1:{PORT}"
TMP = Path(tempfile.mkdtemp(prefix="mute-vms."))
EXTRA = json.dumps([str(ROOT / "tests/fake/vms_extra.py")])
fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra != "" and not ok else ""))


def control(**what):
    urllib.request.urlopen(urllib.request.Request(GOOGLE + "/control", json.dumps(what).encode())).read()


def command(*args, prices="prices.json"):
    return [sys.executable, str(ROOT / "plugins/vms/feed.py"), "--google", GOOGLE, "--gcloud", str(ROOT / "tests/fake/bin/gcloud"),
            "--ssh-keys", str(TMP / "*.pub"), "--prices", str(TMP / prices), *args]


def env(**more):
    return {**os.environ, "FAKE_GCLOUD_TOKEN": str(TMP / "token"), "FAKE_EXTRA_LOG": str(TMP / "extra.log"), **more}


def once(*args, **more):
    done = subprocess.run(command("--once", *args), capture_output=True, text=True, timeout=60, env=env(**more))
    return done.returncode, json.loads(done.stdout) if done.stdout else None, done.stderr


class Running:
    """A feed as mute runs it, and its polls as they come."""

    def __init__(self, *args, **more):
        self.proc = subprocess.Popen(command("-n", "0.3", *args), stdout=subprocess.PIPE, text=True, env=env(**more))
        self.said = []
        threading.Thread(target=lambda: self.said.extend(json.loads(line) for line in self.proc.stdout), daemon=True).start()

    def until(self, want, wait=15):
        """The first poll from now on that is as wanted, or the last one."""
        seen, end = len(self.said), time.time() + wait
        while time.time() < end:
            for poll in self.said[seen:]:
                seen += 1
                if want(poll):
                    return poll
            time.sleep(0.05)
        return self.said[-1] if self.said else {"vms": [], "notes": ["nothing came"], "macs": []}

    def stop(self):
        self.proc.send_signal(signal.SIGTERM)
        return self.proc.wait(10)


def names(poll):
    return [vm["name"] for vm in poll["vms"]]


(TMP / "alice.pub").write_text("ssh-ed25519 ALICEKEY alice@laptop\n")
(TMP / "token").write_text("fake-token")
google = subprocess.Popen([sys.executable, "-I", str(ROOT / "tests/fake/google.py"), str(PORT), str(TMP / "audit.log")])
running = None
try:
    for _ in range(50):
        try:
            control()
            break
        except OSError:
            time.sleep(0.1)

    # ---- names: the catalog's, and images'
    for description, key in {
        "E2 Instance Core running in Americas": "e2 core", "N2D AMD Custom Instance Ram running in Iowa": "n2d custom ram",
        "Compute optimized Core running in Americas": "c2 core", "Memory-optimized Instance Ram running in Americas": "m1 ram",
        "Custom Instance Core running in Americas": "n1 custom core", "N1 Predefined Instance Core running in Americas": "n1 core",
        "Spot Preemptible C4A Arm Instance Core running in Americas": "spot c4a core", "Micro Instance with burstable CPU running in Americas": "f1-micro",
        "Nvidia Tesla A100 80GB GPU running in Americas": gce.gpu_key("nvidia-a100-80gb"), "Nvidia L4 GPU attached to Spot Preemptible VMs running in Iowa": "spot gpu l4",
        "Storage PD Capacity": "pd-standard", "Regional SSD backed PD Capacity in Iowa": "regional pd-ssd",
        "Hyperdisk Balanced High Availability Iops in Iowa": "hyperdisk-balanced-high-availability iops", "Hyperdisk ML Capacity in Iowa": "hyperdisk-ml",
        "Licensing Fee for Windows Server 2012 R2 Datacenter Edition (CPU cost)": "windows 2012 r2",
        "Licensing Fee for Windows Server 2022 Datacenter Edition on g1-small": "windows 2022 shared",
        "C3 Sole Tenancy Instance Core running in Americas": "", "Sole Tenancy Premium for C3 Sole Tenancy Instance Core running in Americas": "",
        "DWS Defined Duration A2 Core running in Americas": "", "Reserved A2 Core in Americas": "", "N2 Custom Extended Instance Ram running in Iowa": "",
        "Nvidia L4 GPU attached to DWS Defined Duration VMs running in Americas": "", "Reserved Nvidia Tesla A100 GPU in Americas": "",
        "Asynchronous Replication Protection - Hyperdisk Balanced Capacity in Iowa": "", "Network Internet Egress": "",
    }.items():
        check(f"price: {description}: {key or 'left out'}", gce.price_key(description) == key, gce.price_key(description))
    for given, want in {
        (("debian-12-bookworm",), "", False): ("Linux", "Debian 12"), (("ubuntu-2404-lts",), "", False): ("Linux", "Ubuntu 24.04"),
        (("ubuntu-pro-2204-lts",), "", False): ("Linux", "Ubuntu Pro 22.04"), ((), "ubuntu-minimal-2404-noble-amd64-v20261217", False): ("Linux", "Ubuntu 24.04"),
        (("rocky-linux-9-optimized-gcp",), "", False): ("Linux", "Rocky Linux 9"), (("centos-stream-9",), "", False): ("Linux", "CentOS Stream 9"),
        (("fedora-cloud",), "fedora-cloud-base-gcp-42-1-1-x86-64", False): ("Linux", "Fedora 42"), ((), "our-windows-11-x64-v3", True): ("Windows", "Windows 11"),
        (("windows-server-2025-dc",), "", True): ("Windows", "Windows Server 2025"), ((), "our-own-image", False): ("?", "our-own-image"),
        ((), "our-own-image", True): ("Windows", "our-own-image"), ((), "", False): ("?", "?"), (("cos-stable",), "", False): ("Linux", "Container-Optimized OS"),
    }.items():
        check(f"runs: {given[0] or given[1] or 'nothing known'}: {want[1]}", gce.what_runs(list(given[0]), *given[1:]) == want, gce.what_runs(list(given[0]), *given[1:]))

    # ---- one poll, with everything
    code, d, err = once("--extra", EXTRA)
    check("one poll", code == 0 and not d["notes"], (code, err, d and d["notes"]))
    check("the project is gcloud's own when none is given", d["project"] == "fake-project")
    check("Google's VMs, and the extra program's", names(d) == ["deb12-x64-alice", "hlk-win11-arm64", "mac26-arm64-rc1-dave-0a1b", "u24-arm-spot", "w2025-x64-bob"], names(d))
    by = {vm["name"]: vm for vm in d["vms"]}
    alice, bob, spot, dave = by["deb12-x64-alice"], by["w2025-x64-bob"], by["u24-arm-spot"], by["mac26-arm64-rc1-dave-0a1b"]
    check("what it runs", [(v["platform"], v["os"], v["arch"]) for v in (alice, bob, spot)] ==
          [("Linux", "Debian 12", "x86_64"), ("Windows", "Windows Server 2025", "x86_64"), ("Linux", "Ubuntu 24.04", "arm64")], [(v["platform"], v["os"], v["arch"]) for v in (alice, bob, spot)])
    check("its size, disk and image", (alice["cpus"], alice["memory_gib"], alice["shared_cpu"]) == (2, 4, True) and alice["disks"][0]["size_gib"] == 20
          and alice["disks"][0]["image"] == "debian-12-bookworm", alice["disks"])
    check("up since", abs(time.time() - alice["started"] - (2 * 86400 + 3 * 3600)) < 60)
    check("your user where one of your keys logs in, none elsewhere", (alice["ip"], alice["ssh_user"], bob["ip"], bob["ssh_user"], spot["ip"]) == ("203.0.113.10", "alice", "203.0.113.11", "", ""))
    # 1 billed vCPU of the 2, 4 GiB, 20 GiB of disk past its free tier.
    check("price: a shared-core E2", abs(alice["hourly"] - (0.02 + 4 * 0.003 + 20 * 0.1 / 730)) < 1e-9 and alice["complete"], alice["hourly"])
    check("price: Windows, without its memory's: marked incomplete", abs(bob["hourly"] - (4 * 0.03 + 4 * 0.05 + 128 * 0.17 / 730)) < 1e-9 and not bob["complete"], bob["hourly"])
    check("price: a spot VM in Belgium, its disk's extra IOPS", spot["spot"] and abs(spot["hourly"] - (0.01 + 4 * 0.001 + (10 * 0.073 + 1000 * 0.0073) / 730)) < 1e-9 and spot["complete"], spot["hourly"])
    check("owners: a label's, without the session; the audit log's; the extra program's", [v["owner"] for v in (alice, bob, spot, dave)] == [
        {"user": "alice", "full": "alice-1f2e", "from": "label"}, {"user": "bob", "full": "bob", "from": "label"},
        {"user": "carol", "full": "carol@example.com", "from": "audit"}, {"user": "dave", "full": "dave-0a1b", "from": "name"}], [v["owner"] for v in (alice, bob, spot, dave)])
    check("only the VM without a label is looked up", (TMP / "audit.log").read_text().split() == ["103"])
    now = time.time()
    check("graphs: Cloud Monitoring's, an hour, oldest first, minutes late", 50 <= len(bob["cpu"]) <= 60 and bob["cpu"] == sorted(bob["cpu"]) and 200 < now - bob["cpu"][-1][0] < 330
          and not bob["mem"] and not bob["live"], (len(bob["cpu"]), now - bob["cpu"][-1][0]))
    check("graphs: the Ops Agent's memory is a fraction", 0.5 < spot["mem"][-1][1] < 0.9, spot["mem"][-1:])
    check("graphs: the extra program's, of now", alice["live"] and now - alice["cpu"][-1][0] < 90 and alice["sensor_rss"] == 96 * 2**20 and "kernel" in alice["notes"])
    check("the extra program does not rename Google's VMs", alice["id"] == "101" and "not its to say" not in names(d))
    check("a Mac's VM", dave["where"] == "utm:bender" and dave["utm"] and dave["live"] and dave["id"] == "utm:bender:mac26-arm64-rc1-dave-0a1b" and dave["hourly"] is None, dave)
    check("the Macs, and what one says", [(m["label"], bool(m["note"])) for m in d["macs"]] == [("bender", False), ("max", True)], d["macs"])

    # ---- other options, together
    results = {}
    jobs = {"all": lambda: once("--all", "--extra", EXTRA), "plain": lambda: once(), "macs": lambda: once("--no-gcp", "--extra", EXTRA),
            "dead": lambda: once("--extra", EXTRA, FAKE_EXTRA_DIE="1"), "missing": lambda: once("--extra", '["/nowhere/program"]'), "bad": lambda: once("--extra", EXTRA, FAKE_EXTRA_BAD="1")}
    threads = [threading.Thread(target=lambda k=k, f=f: results.update({k: f()})) for k, f in jobs.items()]
    [t.start() for t in threads]
    [t.join() for t in threads]
    d = results["all"][1]
    stopped = next((vm for vm in d["vms"] if vm["name"] == "rocky9-stopped"), {})
    check("--all: stopped ones too, last, Google's and the Macs'", names(d)[-2:] == ["rocky9-stopped", "ventura-stopped"], names(d))
    check("a stopped VM pays for its disk only", abs((stopped.get("hourly") or 0) - 20 * 0.1 / 730) < 1e-9 and not stopped.get("cpu"), stopped.get("hourly"))
    d = results["plain"][1]
    plain = next(vm for vm in d["vms"] if vm["name"] == "deb12-x64-alice")
    check("no extra program: Google's VMs alone, E2's memory from its balloon", len(d["vms"]) == 3 and not d["macs"] and not plain["live"] and 0.25 < plain["mem"][-1][1] < 0.4, plain["mem"][-1:])
    d = results["macs"][1]
    check("gcp off: the extra program's VMs alone", d["project"] == "" and [vm["utm"] for vm in d["vms"]] == [True, True] and not d["priced"], names(d))
    for key, why in (("dead", "vms_extra.py stopped (exit status 3)"), ("missing", "program did not start")):
        code, d, err = results[key]
        check(f"an extra program that is {key}: Google's VMs, and a note", code == 0 and len(d["vms"]) == 3 and any(why in n for n in d["notes"]), d["notes"])

    code, d, err = results["bad"]
    check("an extra program that says NaN: what it said before, and a note", code == 0 and len(d["vms"]) == 5 and "bad" not in names(d)
          and any("vms_extra.py said something the VMs page cannot read" in n for n in d["notes"]), (err, d and d["notes"]))

    # ---- as mute runs it
    (TMP / "extra.log").write_text("")
    (TMP / "audit.log").write_text("")
    running = Running("--extra", EXTRA, "-p", "fake-project")
    d = running.until(lambda d: len(d["vms"]) == 5 and any(vm["owner"] and vm["owner"]["user"] == "carol" for vm in d["vms"]))
    check("running: the Macs' VMs and the owners follow", len(d["vms"]) == 5 and not d["notes"], (names(d), d["notes"]))
    control(fail="The service is currently unavailable.")
    d = running.until(lambda d: d["notes"])
    check("Google failing: the last VMs, and why", len(d["vms"]) == 5 and d["notes"] == ["Last poll failed, showing the one before: compute: The service is currently unavailable."], d["notes"])
    control(fail="")
    d = running.until(lambda d: not d["notes"])
    check("and once it answers again, no note", len(d["vms"]) == 5 and not d["notes"], d["notes"])
    (TMP / "token").write_text("second-token")
    control(token="second-token")
    time.sleep(0.6)
    d = running.until(lambda d: True)
    check("an expired token is replaced, and nobody sees it", not any(p["notes"] for p in running.said[-2:]) and len(d["vms"]) == 5, d["notes"])
    (TMP / "token").write_text("")
    control(token="third-token")
    d = running.until(lambda d: d["notes"])
    check("not signed in any more: it says what to run", any("gcloud auth login" in n for n in d["notes"]), d["notes"])
    (TMP / "token").write_text("third-token")
    d = running.until(lambda d: not d["notes"])
    check("signed in again: it goes on", len(d["vms"]) == 5 and not d["notes"], d["notes"])
    check("the audit log is asked once per VM", (TMP / "audit.log").read_text().split() == ["103"], (TMP / "audit.log").read_text().split())
    code = running.stop()
    check("told to stop, it ends well, and its extra program too", code == 0 and (TMP / "extra.log").read_text().split() == ["started", "stopped"], (code, (TMP / "extra.log").read_text()))

    (TMP / "token").write_text("")
    code, d, err = once("-p", "fake-project", "--prices", str(TMP / "none.json"))
    check("--once, not signed in: an error", code == 1 and "gcloud auth login" in err and "Traceback" not in err, err)
    (TMP / "token").write_text("third-token")

    # ---- the plugin's settings
    sys.modules["aiohttp"] = types.SimpleNamespace(web=None)
    import plugin as vms  # noqa: E402

    def set_up(**config):
        stub = types.SimpleNamespace(config=config, state_dir=TMP / "state", log=types.SimpleNamespace(info=lambda *a: None), page={},
                                     route=lambda *a: routes.append(a), task=lambda *a: None, on_shutdown=lambda *a: None)
        routes = []
        vms.setup(stub)
        return routes[0][2].__self__.command()

    cmd = set_up(project="p", vmtop="~/x/vmtop.py", ssh=True, utm=True, utm_configs=[], extra="~/bin/more.py --flag 'two words'", all=True)
    extra = json.loads(cmd[cmd.index("--extra") + 1])
    check("settings: the extra program's words, ~ spelled out; vmtop's old ones let through", extra == [os.path.expanduser("~/bin/more.py"), "--flag", "two words"] and "--all" in cmd
          and not any("vmtop" in word for word in cmd), cmd)
    for config, why in (({"projet": "p"}, "no setting projet"), ({"gcp": False}, "nothing to show")):
        try:
            set_up(**config)
            said = "loaded"
        except ValueError as e:
            said = str(e)
        check(f"settings: {config} is refused", why in said, said)
finally:
    if running and running.proc.poll() is None:
        running.proc.kill()
    google.kill()

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
