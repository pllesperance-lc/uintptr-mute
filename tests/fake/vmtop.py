"""A stand-in for lc_sensor's vmtop.py, for the VMs plugin's tests: the names
plugins/vms/vmtop_feed.py uses, with made-up VMs. Nothing reaches Google, a Mac or SSH.

Three GCE VMs (one that measures itself, with notes and a sensor, one spot), two Macs: one
with two VMs, one that does not answer. FAKE_VMTOP_FAIL=1 makes every poll fail, as an expired
login does. What Cloud Monitoring measures (the VMs without lc_guest) is LAG seconds late.

Keep its names those of the real vmtop.py: while this one still had the SensorProber that
lc_sensor had replaced, the tests passed and the real VMs page did not work (2026-12-28).

Owners: alice's VM has the owner label alice-1f2e (a session's), bob's the label bob, the spot
VM none (tests/fake/bin/gcloud says carol@example.com created it); on the Mac,
mac26-arm64-rc1-dave-0a1b names its owner, hlk-win11-arm64 none."""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace
from typing import Any

DEFAULT_PROJECT = "fake-project"
DEFAULT_INTERVAL = 10.0
GRAPH_WIDTH = 12
GRAPH_STEP = 300
FOOTNOTES = ("List-price estimate (fake).", "Graphs: made up.")


class ApiError(Exception):
    pass


@dataclass
class MachineType:
    cpus: float
    memory_gib: float
    shared: bool


@dataclass
class Disk:
    type: str
    size_gib: float
    region: str = ""
    regional: bool = False
    image: str = ""


@dataclass
class Vm:
    instance_id: str
    name: str
    zone: str
    machine_type: str
    status: str
    started: datetime | None
    spot: bool = False
    platform: str = "?"
    os: str = "?"
    arch: str = "?"
    machine: MachineType | None = None
    gpus: list = field(default_factory=list)
    disks: list = field(default_factory=list)
    cpu: list = field(default_factory=list)
    memory: list = field(default_factory=list)
    where: str = ""
    pressure: str = ""
    live: bool = False
    sensor_rss: float | None = None
    sensor_cpu: list = field(default_factory=list)
    sensor_test: bool = False
    guest: dict = field(default_factory=dict)
    hourly: float = 0.0

    @property
    def utm(self) -> bool:
        return self.where.startswith("utm:")

    @property
    def running(self) -> bool:
        return self.status == "RUNNING"


def wave(now: float, base: float, swing: float, phase: float, minutes: int = 60) -> list[tuple[float, float]]:
    end = now // 60 * 60
    return [(end - 60 * i, max(0.0, min(1.0, base + swing * math.sin(i / 6 + phase)))) for i in range(minutes)]


class Api:
    def __init__(self, gcloud: str) -> None:
        self.gcloud = gcloud


class CatalogLoader:
    def __init__(self, api: Api) -> None:
        self.catalog = object()
        self.status = ""


LAG = 240


def aggregated(api: Api, project: str, kind: str, fields: str, filter_: str | None = None) -> list[dict[str, Any]]:
    """The API's list, of instances only: as Google does, it gives only the fields asked for."""
    assert kind == "instances", kind
    items = [{"id": i, "labels": LABELS.get(i, {}),
              "networkInterfaces": [{"accessConfigs": [{"natIP": ip}] if ip else [{}]}],
              "metadata": {"items": [{"key": "enable-guest-attributes", "value": "TRUE"},
                                     *([{"key": "ssh-keys", "value": SSH_KEYS[i]}] if i in SSH_KEYS else [])]}}
             for i, ip in ADDRESSES.items()]
    return [{k: v for k, v in item.items() if k in ("id", "labels") or f"{k}(" in fields} for item in items]


def parse_vm(item: dict[str, Any], disks: dict[str, Disk]) -> Vm:
    """vmtop's turns an instance of the API's list into a Vm; here they are made up."""
    return made_up(time.time())[item["id"]]


# A GCE VM's labels, by id.
LABELS = {"101": {"purpose": "sensor-test", "owner": "alice-1f2e"}, "102": {"purpose": "sensor-test", "owner": "bob"}}
ADDRESSES = {"101": "203.0.113.10", "102": "203.0.113.11", "103": "", "104": ""}
# tests/test-server's config makes ALICEKEY one of this user's keys; bob's is not.
SSH_KEYS = {"101": "root:ssh-rsa OTHERKEY\nalice:ssh-ed25519 ALICEKEY alice@laptop", "102": "bob:ssh-ed25519 BOBKEY"}


def made_up(now: float) -> dict[str, Vm]:
    started = datetime.fromtimestamp(now - 2 * 86400 - 3 * 3600).astimezone()
    late = now - LAG
    vms = [
        Vm("101", "deb12-x64-alice", "us-central1-f", "e2-standard-2", "RUNNING", started, platform="Linux",
           os="Debian 12", arch="x86_64", machine=MachineType(2, 4, False), cpu=wave(late, .05, .03, 0),
           disks=[Disk("pd-balanced", 20, image="debian-12-bookworm")], sensor_test=True, hourly=0.035),
        Vm("102", "w2025-x64-bob", "us-central1-f", "n2-standard-4", "RUNNING",
           datetime.fromtimestamp(now - 2.5 * 3600).astimezone(), platform="Windows", os="Windows Server 2025",
           arch="x86_64", machine=MachineType(4, 16, False), cpu=wave(late, .55, .3, 3, 40),
           disks=[Disk("pd-balanced", 128, image="windows-server-2025-dc")], sensor_test=True, hourly=0.2057),
        Vm("103", "u24-arm-spot", "europe-west1-b", "t2a-standard-1", "RUNNING",
           datetime.fromtimestamp(now - 50 * 60).astimezone(), spot=True, platform="Linux", os="Ubuntu 24.04",
           arch="arm64", machine=MachineType(1, 4, False), cpu=wave(late, .9, .08, 0, 45),
           memory=wave(late, .7, .1, 0, 45), hourly=0.0121),
        Vm("104", "rocky9-stopped", "us-central1-f", "e2-medium", "TERMINATED", None,
           platform="Linux", os="Rocky Linux 9", arch="x86_64", machine=MachineType(1, 4, True)),
    ]
    for vm in vms:
        vm.where = vm.zone
    return {vm.instance_id: vm for vm in vms}


class Poller:
    def __init__(self, api: Api, project: str, all_states: bool) -> None:
        self.api, self.project, self.all_states = api, project, all_states
        self.usage_error = ""

    def poll(self) -> list[Vm]:
        if os.environ.get("FAKE_VMTOP_FAIL"):
            raise ApiError("Not signed in to gcloud: run gcloud auth login")
        vms = [parse_vm(item, {}) for item in aggregated(self.api, self.project, "instances", "id,labels")]
        return [vm for vm in vms if vm.running or self.all_states]


class GuestReader:
    """alice's VM has an lc_guest, which measures the VM itself, now, and its sensor."""

    def __init__(self, attributes: Any, interval: float = 60) -> None:
        self.attributes = attributes
        self.guest: dict[str, dict[str, Any]] = {}

    def aim(self, vms: list[Vm]) -> None:
        self.guest = {vm.name: self.attributes(vm.zone, vm.name) for vm in vms if vm.running and vm.sensor_test}

    def apply(self, vm: Vm, now: float | None = None) -> None:
        now = time.time()
        vm.guest = self.guest.get(vm.name, {})
        if vm.guest:
            vm.cpu, vm.memory, vm.live = wave(now, .05, .03, 0), wave(now, .33, .02, 1), True
            vm.sensor_rss, vm.sensor_cpu = 96 * 2**20, wave(now, .02, .015, 2, 30)

    def start(self) -> None: ...
    def read(self) -> None: ...
    def close(self) -> None: ...


def read_guest_attributes(api: Api, project: str, zone: str, name: str) -> dict[str, Any]:
    test = {"step": "upgrade", "state": "running", "at": time.time() - 300}
    return {"test": test} if name == "deb12-x64-alice" else {}


@dataclass
class Mac:
    label: str
    reply: dict | None = None
    error: str = ""
    asked: float = 0.0


def vm_owner(name: str) -> str:
    """utm_common's: what follows the channel in mac26-arm64-<channel>-<owner>."""
    channel, dash, owner = name.removeprefix("mac26-arm64-").partition("-") if name.startswith("mac26-arm64-") else ("", "", "")
    return owner if dash and channel and owner else ""


utm_common = SimpleNamespace(service_paths=lambda: ["~/.config/fake/utm_server.json", "~/.config/fake/utm_server_max.json"],
                             vm_owner=vm_owner)


class UtmWatcher:
    def __init__(self, paths: list[str], interval: float) -> None:
        now = time.time()
        self.macs = [Mac("bender", {"vms": True}, "", now),
                     Mac("max", None, "no answer within 30s: is the Mac asleep?", 0.0)]

    def wait(self) -> None: ...
    def close(self, grace: float = 2) -> None: ...

    def vms(self, all_states: bool) -> list[Vm]:
        now = time.time()
        return [Vm("utm:bender:hlk-win11-arm64", "hlk-win11-arm64", "", "", "RUNNING",
                   datetime.fromtimestamp(now - 23 * 60).astimezone(), platform="Windows", os="Windows",
                   arch="arm64", machine=MachineType(2, 8, False), cpu=wave(now, .3, .25, 1, 23),
                   memory=wave(now, .4, .05, 2, 23), where="utm:bender", live=True, pressure="warn"),
                Vm("utm:bender:mac26-arm64-rc1-dave-0a1b", "mac26-arm64-rc1-dave-0a1b", "", "", "RUNNING",
                   datetime.fromtimestamp(now - 3 * 3600).astimezone(), platform="macOS", os="macOS 26",
                   arch="arm64", machine=MachineType(4, 8, False), cpu=wave(now, .2, .1, 0),
                   memory=wave(now, .5, .05, 1), where="utm:bender", live=True)]


def every_vm(vms: list[Vm], utm: UtmWatcher | None, all_states: bool) -> list[Vm]:
    return sorted([*vms, *(utm.vms(all_states) if utm else [])], key=lambda vm: (not vm.running, vm.name))


def estimate(vm: Vm, catalog: Any) -> SimpleNamespace:
    return SimpleNamespace(hourly=vm.hourly, complete=vm.name != "w2025-x64-bob")


def guest_notes(guest: dict[str, Any], now: float) -> str:
    test = guest.get("test") or {}
    return f"{test['step']} since {time.strftime('%H:%M', time.localtime(test['at']))}, 2 kernel warnings" if test else ""


def mac_note(mac: Mac) -> str:
    return f"utm:{mac.label}: {mac.error}" if mac.error else ""
