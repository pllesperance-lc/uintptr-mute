#!/usr/bin/env python3
"""The VMs view's data, one JSON line per poll: a Google Cloud project's VMs (gce.py), and what
an extra program of yours adds to them, VMs of its own included (Extra).

plugin.py starts it while a page shows the VMs, with the options it makes of mute's
[plugins.vms], and stops it a while after. By hand, for one poll:

    python3 plugins/vms/feed.py -p PROJECT --once
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gce  # noqa: E402

Json = dict[str, Any]

# Where gcloud tends to be when PATH (a service's, say) lacks it.
GCLOUD_PLACES = ("/opt/homebrew/bin", "/usr/local/bin", "~/google-cloud-sdk/bin", "/usr/lib/google-cloud-sdk/bin",
                 "/snap/bin")
FOOTNOTES = [
    "List prices: no discounts, traffic or snapshots. + = some parts not priced.",
    "Graphs: the last hour, a point a minute. Google Cloud Monitoring is a few minutes late; it has every VM's CPU, "
    "and the memory of Linux VMs on E2 machines or with the Ops Agent.",
]
# The four hex digits a session's owner label can end with (maxime-b183): the person is before them.
SESSION_TAG = re.compile(r"^(.+)-[0-9a-f]{4}$")
CREATOR_RETRY = 600  # seconds before the audit log is asked again after a failure

# Everything the page reads of a VM, as it is when nothing is known of it.
UNKNOWN: Json = {
    "id": "", "name": "", "owner": None, "owner_note": "", "where": "", "utm": False, "live": False, "zone": "",
    "machine_type": "", "status": "RUNNING", "running": True, "started": None, "spot": False, "platform": "?", "os": "?",
    "arch": "?", "cpus": None, "memory_gib": None, "shared_cpu": False, "gpus": [], "disks": [], "cpu": [], "mem": [],
    "pressure": "", "sensor_cpu": [], "sensor_rss": None, "hourly": None, "complete": True, "notes": "", "ip": "",
    "ssh_user": "", "labels": {},
}
# What an extra program may say of a Google Cloud VM.
MEASURED = ("cpu", "mem", "live", "sensor_cpu", "sensor_rss", "pressure", "notes")
GRAPHS = ("cpu", "mem", "sensor_cpu")


class Extra:
    """The program `extra` names, which knows of the VMs what Google does not. It runs as long
    as the feed: it reads a line of JSON at each poll, the Google Cloud VMs, and writes one
    whenever it has something new, which replaces the one before (README.md has both). Its end
    of input is when to stop. One that dies is started again RETRY seconds later."""

    RETRY = 30
    GRACE = 6  # seconds it has to clean up; plugin.py gives the feed 10

    def __init__(self, command: list[str]) -> None:
        # A Python program runs with mute's Python: a service's PATH may only have an old one.
        self.command = [sys.executable, *command] if command[0].endswith(".py") else command
        self.name = Path(command[0]).name
        self.said: Json = {}
        self.note = ""
        self.proc: subprocess.Popen[str] | None = None
        self.reader: threading.Thread | None = None
        self.retry_at = 0.0

    def start(self) -> None:
        try:
            self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        except OSError as e:
            self.failed(f"did not start: {e.strerror or e}")
            return
        self.reader = threading.Thread(target=self.read, args=(self.proc,), daemon=True)
        self.reader.start()

    def failed(self, why: str) -> None:
        self.proc, self.said = None, {}
        self.retry_at = time.monotonic() + self.RETRY
        self.note = f"{self.name} {why}; trying again in {self.RETRY}s"

    def read(self, proc: subprocess.Popen[str]) -> None:
        assert proc.stdout
        for line in proc.stdout:
            try:
                said = json.loads(line, parse_constant=lambda _: None)  # NaN is no number to a browser
                if not isinstance(said, dict):
                    continue
                known = {"macs": [{"label": "?", "note": "", "asked": None, **mac} for mac in said.get("macs") or []],
                         "vms": [extra_vm(vm) for vm in said.get("vms") or []],
                         "about": {ident: measures(about) for ident, about in (said.get("about") or {}).items()},
                         "notes": [str(n) for n in said.get("notes") or []],
                         "footnotes": [str(n) for n in said.get("footnotes") or []]}
            except json.JSONDecodeError:
                continue  # not for the feed
            except (AttributeError, TypeError, ValueError) as e:
                self.note = f"{self.name} said something the VMs page cannot read: {type(e).__name__}: {e}"
                continue
            self.said, self.note = known, ""

    def tell(self, poll: Json) -> None:
        if self.proc is not None and self.proc.poll() is not None:
            self.failed(f"stopped (exit status {self.proc.returncode})")
        if self.proc is None and time.monotonic() >= self.retry_at:
            self.start()
        if self.proc is not None and self.proc.stdin:
            try:
                self.proc.stdin.write(json.dumps(poll) + "\n")
                self.proc.stdin.flush()
            except OSError:
                pass  # it is gone: the next poll says so

    def finish(self, wait: float) -> None:
        """No more polls: its last words, then its end."""
        if self.proc is None:
            return
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(wait)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        if self.reader:
            self.reader.join(1)
        if self.proc.returncode:
            self.note = f"{self.name} stopped (exit status {self.proc.returncode})"


class Creators:
    """Who created the VMs that have no owner label, from the project's audit log: asked once per
    VM, on a thread of its own, since a search that finds nothing can take 20 s."""

    def __init__(self, google: gce.Google, project: str) -> None:
        self.google, self.project = google, project
        self.found: dict[str, str] = {}  # instance id → account, "" when the log has none
        self.failed: dict[str, tuple[float, str]] = {}  # instance id → (when, why)
        self.wanted: list[str] = []
        self.wake = threading.Event()

    def aim(self, vms: list[Json]) -> None:
        self.wanted = [vm["id"] for vm in vms if not vm["labels"].get("owner")]
        self.wake.set()

    def ask(self) -> None:
        for ident in self.wanted:
            if ident in self.found or time.time() - self.failed.get(ident, (0.0, ""))[0] < CREATOR_RETRY:
                continue
            try:
                self.found[ident] = gce.creator(self.google, self.project, ident)
            except gce.GoogleError as e:
                self.failed[ident] = time.time(), str(e)

    def run(self) -> None:
        while True:
            self.wake.wait()
            self.wake.clear()
            self.ask()

    def owner(self, ident: str) -> tuple[Json | None, str]:
        account = self.found.get(ident)
        if account:
            return {"user": account.partition("@")[0], "full": account, "from": "audit"}, ""
        if account == "":
            return None, "not in the audit log, which keeps 400 days"
        if ident in self.failed:
            return None, f"the audit log could not be read: {self.failed[ident][1]}"
        return None, "looking it up in the audit log"


def owned(name: str, how: str) -> Json:
    """maxime-b183 is maxime's."""
    m = SESSION_TAG.match(name)
    return {"user": m[1] if m else name, "full": name, "from": how}


def points(series: Any) -> list[list[float]]:
    return [[round(t), round(v, 4)] for t, v in series or []]


def measures(vm: Json) -> Json:
    """What an extra program says a VM measured, its graphs in the page's shape."""
    return {k: points(v) if k in GRAPHS else v for k, v in vm.items() if k in MEASURED}


def cloud_vm(vm: Json, prices: gce.Prices, creators: Creators, about: Json) -> Json:
    """A Google Cloud VM as the page reads it."""
    out = {**UNKNOWN, **{k: v for k, v in vm.items() if k in UNKNOWN}, "where": vm["zone"]}
    label = vm["labels"].get("owner")
    out["owner"], out["owner_note"] = (owned(label, "label"), "") if label else creators.owner(vm["id"])
    if prices.table:
        out["hourly"], out["complete"] = gce.cost(vm, prices)
    out |= {k: points(out[k]) for k in GRAPHS}
    return out | about if vm["running"] else out


def extra_vm(vm: Json) -> Json:
    """A VM an extra program has: on a Mac, by the Mac's label."""
    out = {**UNKNOWN, **{k: v for k, v in vm.items() if k in UNKNOWN}, **measures(vm), "utm": True, "live": True}
    out["where"] = f"utm:{vm.get('mac') or '?'}"
    out["id"] = out["id"] or f"{out['where']}:{out['name']}"
    out["running"] = out["status"] == "RUNNING"
    out["owner"] = owned(str(vm["owner"]), "name") if vm.get("owner") else None
    return out


def snapshot(args: argparse.Namespace, vms: list[Json], project: gce.Project | None, prices: gce.Prices | None,
             creators: Creators | None, extra: Extra | None, error: str) -> Json:
    """What the page shows."""
    said = extra.said if extra else {}
    about = said.get("about", {})
    shown = [cloud_vm(vm, prices, creators, about.get(vm["id"], {})) for vm in vms] if prices and creators else []
    shown += [vm for vm in said.get("vms", []) if vm["running"] or args.all]
    notes = [error, prices.note if prices else "", project.note if project else "", extra.note if extra else "",
             *said.get("notes", [])]
    return {"t": time.time(), "project": args.project if args.gcp else "", "interval": args.interval, "all": args.all,
            "priced": bool(prices and prices.table), "vms": sorted(shown, key=lambda vm: (not vm["running"], vm["name"])),
            "notes": [n for n in notes if n],
            "macs": said.get("macs", []), "footnotes": [*(FOOTNOTES if args.gcp else []), *said.get("footnotes", [])]}


def options() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("-p", "--project", default="", help="Google Cloud project (default: gcloud's own)")
    p.add_argument("-n", "--interval", type=float, default=10, help="seconds between polls (default: %(default)s)")
    p.add_argument("-a", "--all", action="store_true", help="stopped and suspended VMs too")
    p.add_argument("--no-gcp", action="store_false", dest="gcp", help="only what --extra has")
    p.add_argument("--extra", type=json.loads, default=[], metavar="JSON",
                   help="a program that adds to the VMs, as a JSON list of its command's words")
    p.add_argument("--ssh-keys", default="~/.ssh/*.pub", metavar="GLOB",
                   help="your public keys, to tell the user you log in to a VM as (default: %(default)s)")
    p.add_argument("--gcloud", default="gcloud", help="the gcloud program (default: found on PATH)")
    p.add_argument("--quota-project", default="", help="project the price catalog's API quota is charged to")
    p.add_argument("--prices", type=Path, default=Path("~/.cache/mute-vms/prices.json"), help="where the price catalog is kept")
    p.add_argument("--google", default="", metavar="URL", help="where Google's APIs are, for the tests")
    p.add_argument("--once", action="store_true", help="one poll, with the extra program's answer to it, then exit")
    return p.parse_args()


def main() -> int:
    args = options()
    # SIGTERM (mute stopping the feed) unwinds like Ctrl-C, out of a poll too, so that the extra
    # program is told to stop.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    project = prices = creators = None
    extra = Extra(args.extra) if args.extra else None
    vms: list[Json] = []
    try:
        if args.gcp:
            gcloud = shutil.which(os.path.expanduser(args.gcloud)) or shutil.which(
                "gcloud", path=os.pathsep.join(os.path.expanduser(d) for d in GCLOUD_PLACES))
            if gcloud is None:
                print(f"{args.gcloud} is not found: the VMs need it to log in to Google Cloud (gcloud in [plugins.vms])", file=sys.stderr)
                return 1
            # gcloud finds its own helpers (its python) beside it, and so does the extra program find gcloud.
            os.environ["PATH"] = os.pathsep.join([os.path.dirname(gcloud), os.environ.get("PATH", "")])
            google = gce.Google(gcloud, args.quota_project, args.google)
            args.project = args.project or google.run_gcloud("config", "get-value", "project")
            if not args.project:
                print("No Google Cloud project: set project in [plugins.vms] of mute's config", file=sys.stderr)
                return 2
            project = gce.Project(google, args.project, args.all, gce.public_keys(args.ssh_keys))
            prices = gce.Prices(google, args.prices.expanduser())
            creators = Creators(google, args.project)
            if not args.once:
                threading.Thread(target=prices.keep_fresh, daemon=True).start()
                threading.Thread(target=creators.run, daemon=True).start()
            elif prices.due():
                prices.fetch()
        while True:
            error = ""
            if project and creators:
                try:
                    vms = project.poll()
                    creators.aim(vms)
                except gce.GoogleError as e:
                    error = f"Last poll failed, showing the one before: {e}" if vms else str(e)
            if extra:
                extra.tell({"project": args.project, "interval": args.interval, "once": args.once,
                            "vms": [{k: vm[k] for k in ("id", "name", "zone", "running", "started", "labels")} for vm in vms]})
            if args.once:
                if creators:
                    creators.ask()
                if extra:
                    extra.finish(60)
            print(json.dumps(snapshot(args, vms, project, prices, creators, extra, error), separators=(",", ":")), flush=True)
            if args.once:
                return 0
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:  # mute went away
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except gce.GoogleError as e:
        print(e, file=sys.stderr)
        return 1
    finally:
        if extra:
            extra.finish(extra.GRACE)


if __name__ == "__main__":
    sys.exit(main())
