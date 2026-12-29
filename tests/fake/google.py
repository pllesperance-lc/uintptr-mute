"""A stand-in for Google's APIs, for the VMs plugin's tests: `[plugins.vms] google` sends
plugins/vms/gce.py here, so nothing reaches the real ones.

    python3 -I tests/fake/google.py PORT LOG

Four Compute Engine VMs in fake-project: alice's (E2, Linux, two days up), bob's (Windows
Server, on N2), a spot one on Arm without an owner label, which the audit log says carol made,
and a stopped one. What Cloud Monitoring measured is LAG seconds late. As Google does, it wants
the access token (tests/fake/bin/gcloud's), gives only the fields asked for, applies the status
filter, and gives lists in pages. Each audit-log search is a line of LOG, the instance's id.

POST /control {"fail": "why"} makes every Compute Engine call fail until {"fail": ""}, and
{"token": "…"} changes the token it takes, as when one expires.
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

LAG = 240
PROJECT = "fake-project"
WWW = f"https://www.googleapis.com/compute/v1/projects/{PROJECT}"
CONTROL = {"fail": "", "token": "fake-token"}
STARTED = time.time()


def ago(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000-00:00", time.gmtime(STARTED - seconds))


def instance(ident: str, name: str, zone: str, kind: str, up: float, licence: str, **more: Any) -> dict[str, Any]:
    return {"id": ident, "name": name, "zone": f"{WWW}/zones/{zone}", "machineType": f"{WWW}/zones/{zone}/machineTypes/{kind}",
            "status": "RUNNING", "creationTimestamp": ago(up + 60), "lastStartTimestamp": ago(up), "labels": {},
            "scheduling": {"provisioningModel": "STANDARD", "preemptible": False}, "cpuPlatform": "not asked for",
            "disks": [{"boot": True, "type": "PERSISTENT", "source": f"{WWW}/zones/{zone}/disks/{name}", "architecture": "X86_64",
                       "licenses": [f"https://www.googleapis.com/compute/v1/projects/{licence}"]}],
            "networkInterfaces": [{"accessConfigs": [{"natIP": more.pop("ip")}] if "ip" in more else [{}]}],
            "metadata": {"items": [{"key": "enable-guest-attributes", "value": "TRUE"},
                                   *([{"key": "ssh-keys", "value": more.pop("keys")}] if "keys" in more else [])]}, **more}


# tests/test-server's config makes ALICEKEY one of this user's keys; bob's is not.
INSTANCES = [
    instance("101", "deb12-x64-alice", "us-central1-f", "e2-medium", 2 * 86400 + 3 * 3600, "debian-cloud/global/licenses/debian-12-bookworm",
             ip="203.0.113.10", keys="root:ssh-rsa OTHERKEY\nalice:ssh-ed25519 ALICEKEY alice@laptop",
             labels={"purpose": "sensor-test", "owner": "alice-1f2e"}),
    instance("102", "w2025-x64-bob", "us-central1-f", "n2-standard-4", 2.5 * 3600, "windows-cloud/global/licenses/windows-server-2025-dc",
             ip="203.0.113.11", keys="bob:ssh-ed25519 BOBKEY", labels={"owner": "bob"}),
    instance("103", "u24-arm-spot", "europe-west1-b", "t2a-standard-1", 50 * 60, "ubuntu-os-cloud/global/licenses/ubuntu-2404-lts",
             scheduling={"provisioningModel": "SPOT", "preemptible": True}),
    instance("104", "rocky9-stopped", "us-central1-f", "e2-medium", 9 * 86400, "rocky-linux-cloud/global/licenses/rocky-linux-9",
             status="TERMINATED", labels={"owner": "alice"}),
]
INSTANCES[1]["disks"][0]["guestOsFeatures"] = [{"type": "WINDOWS"}]
INSTANCES[2]["disks"][0]["architecture"] = "ARM64"
DISKS = {"deb12-x64-alice": ("pd-balanced", 20, "debian-12-bookworm-v20261215"), "w2025-x64-bob": ("pd-ssd", 128, "windows-server-2025-dc-v20261216"),
         "u24-arm-spot": ("hyperdisk-balanced", 10, "ubuntu-2404-noble-arm64-v20261222"), "rocky9-stopped": ("pd-balanced", 20, "rocky-linux-9-v20261210")}
MACHINES = {"e2-medium": (2, 4, True), "n2-standard-4": (4, 16, False), "t2a-standard-1": (1, 4, False)}


def sku(description: str, price: float, region: str = "us-central1", unit: str = "h", usage: str = "OnDemand", free_tier: bool = False) -> dict[str, Any]:
    rate = {"unitPrice": {"units": str(int(price)), "nanos": round(price % 1 * 1e9)}}
    return {"description": description, "category": {"usageType": usage}, "serviceRegions": [region], "pricingInfo": [
        {"pricingExpression": {"usageUnit": unit, "tieredRates": [*([{"unitPrice": {"units": "0", "nanos": 0}}] if free_tier else []), rate]}}]}


# Made-up round prices; the names are the catalog's. The N2's has no memory price: bob's is incomplete.
SKUS = [
    sku("E2 Instance Core running in Americas", 0.02), sku("E2 Instance Ram running in Americas", 0.003, unit="GiBy.h"),
    sku("E2 Instance Core running in Belgium", 9, "europe-west1"), sku("E2 Custom Instance Core running in Americas", 9),
    sku("E2 Instance Core running in Americas", 8, usage="Commit1Yr"), sku("Spot Preemptible E2 Instance Core running in Americas", 7, usage="Preemptible"),
    sku("N2 Instance Core running in Americas", 0.03), sku("N2 Sole Tenancy Instance Core running in Americas", 9),
    sku("Balanced PD Capacity", 0.1, unit="GiBy.mo", free_tier=True), sku("SSD backed PD Capacity", 0.17, unit="GiBy.mo"),
    sku("Regional Balanced PD Capacity", 9, unit="GiBy.mo"),
    sku("Spot Preemptible T2A Arm Instance Core running in Belgium", 0.01, "europe-west1", usage="Preemptible"),
    sku("Spot Preemptible T2A Arm Instance Ram running in Belgium", 0.001, "europe-west1", "GiBy.h", "Preemptible"),
    sku("Hyperdisk Balanced Capacity in Belgium", 0.073, "europe-west1", "GiBy.mo"),
    sku("Hyperdisk Balanced IOPS in Belgium", 0.0073, "europe-west1", "mo"),
    sku("Licensing Fee for Windows Server 2025 Datacenter Edition (CPU cost)", 0.05, "global"),
]


def wave(minutes: int, base: float, swing: float, phase: float) -> list[tuple[float, float]]:
    end = (time.time() - LAG) // 60 * 60
    return [(end - 60 * i, max(0.0, min(1.0, base + swing * math.sin(i / 6 + phase)))) for i in range(minutes)]


# Metric → instance → (its last hour, what a 1.0 is in the metric's unit).
METRICS = {"cpu/utilization": {"101": (wave(60, .05, .03, 0), 1), "102": (wave(60, .55, .3, 3), 1), "103": (wave(45, .9, .08, 0), 1)},
           "balloon/ram_used": {"101": (wave(60, .33, .02, 1), 4 * 2**30)},
           "memory/percent_used": {"103": (wave(45, .7, .1, 0), 100)}}


def only(value: Any, fields: str) -> Any:
    """A partial response, as Google's `fields` asks for it: a,b(c,d/e),items/*/f."""
    if not fields:
        return value
    parts, depth, start = [], 0, 0
    for i, c in enumerate(fields + ","):
        depth += (c == "(") - (c == ")")
        if c == "," and not depth:
            parts.append(fields[start:i])
            start = i + 1

    def pick(value: Any, part: str) -> Any:
        m = re.match(r"([^/(]+)(?:/(.*)|\((.*)\))?$", part, re.S)
        assert m, part
        inner = m[2] or m[3] or ""
        if isinstance(value, list):
            return [pick(v, part) for v in value]
        keys = list(value) if m[1] == "*" else [m[1]]
        return {k: only(value[k], inner) for k in keys if k in value}

    def merge(a: Any, b: Any) -> Any:
        if isinstance(a, list):
            return [merge(x, y) for x, y in zip(a, b)]
        return {**a, **{k: merge(a[k], v) if k in a and isinstance(v, (dict, list)) else v for k, v in b.items()}} if isinstance(a, dict) else b
    out = pick(value, parts[0])
    for part in parts[1:]:
        out = merge(out, pick(value, part))
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None: ...

    def answer(self, value: Any, status: int = 200) -> None:
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, status: int, why: str) -> None:
        self.answer({"error": {"code": status, "message": why}}, status)

    def body(self) -> dict[str, Any]:
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")

    def allowed(self) -> bool:
        if self.headers.get("Authorization") == f"Bearer {CONTROL['token']}":
            return True
        self.refuse(401, "Request had invalid authentication credentials.")
        return False

    def do_POST(self) -> None:
        body = self.body()
        if self.path == "/control":
            CONTROL.update(body)
            return self.answer(CONTROL)
        if not self.allowed():
            return None
        if self.path != "/logging/v2/entries:list":
            return self.refuse(404, f"no {self.path}")
        ident = re.search(r'instance_id="(\d+)"', body["filter"])
        assert ident and body["resourceNames"] == [f"projects/{PROJECT}"], body
        if not body.get("pageToken"):  # an empty page first, as when the log is long
            with open(sys.argv[2], "a") as log:
                log.write(ident[1] + "\n")
            return self.answer({"nextPageToken": "more"})
        made = {"protoPayload": {"authenticationInfo": {"principalEmail": "carol@example.com"}}}
        return self.answer({"entries": [made]} if ident[1] == "103" else {})

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        ask = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = unquote(url.path)
        if not self.allowed():
            return None
        if path.startswith("/compute/") and CONTROL["fail"]:
            return self.refuse(503, CONTROL["fail"])
        places: dict[str, Any] = {}
        if path == f"/compute/compute/v1/projects/{PROJECT}/aggregated/instances":
            wanted = [i for i in INSTANCES if i["status"] == "RUNNING"] if ask.get("filter") == 'status = "RUNNING"' else INSTANCES
            for i in wanted:
                places.setdefault("zones/" + i["zone"].rsplit("/", 1)[-1], {"instances": []})["instances"].append(i)
            places["zones/empty-a"] = {"warning": {"code": "NO_RESULTS_ON_PAGE"}}
        elif path == f"/compute/compute/v1/projects/{PROJECT}/aggregated/disks":
            for i in INSTANCES:
                kind, size, image = DISKS[i["name"]]
                zone = i["zone"].rsplit("/", 1)[-1]
                places.setdefault(f"zones/{zone}", {"disks": []})["disks"].append(
                    {"selfLink": i["disks"][0]["source"], "type": f"{WWW}/zones/{zone}/diskTypes/{kind}", "sizeGb": str(size),
                     "sourceImage": f"{WWW}/global/images/{image}", **({"provisionedIops": "4000"} if kind.startswith("hyper") else {})})
        elif m := re.fullmatch(rf"/compute/compute/v1/projects/{PROJECT}/zones/[^/]+/machineTypes/([^/]+)", path):
            cpus, memory, shared = MACHINES[m[1]]
            return self.answer(only({"name": m[1], "guestCpus": cpus, "memoryMb": memory * 1024, "isSharedCpu": shared}, ask.get("fields", "")))
        elif path == f"/monitoring/v3/projects/{PROJECT}/timeSeries":
            found = next(v for k, v in METRICS.items() if k in ask["filter"])
            stamp = "%Y-%m-%dT%H:%M:%SZ"
            return self.answer(only({"timeSeries": [
                {"metric": {}, "resource": {"type": "gce_instance", "labels": {"instance_id": i, "zone": "z"}},
                 "points": [{"interval": {"startTime": "", "endTime": time.strftime(stamp, time.gmtime(t))}, "value": {"doubleValue": v * one}}
                            for t, v in hour if ask["interval.startTime"] < time.strftime(stamp, time.gmtime(t)) <= ask["interval.endTime"]]}
                for i, (hour, one) in found.items()]}, ask.get("fields", "")))
        elif path == "/cloudbilling/v1/services/6F81-5844-456A/skus":
            at = int(ask.get("pageToken") or 0)
            return self.answer({"skus": SKUS[at:at + 6], "nextPageToken": str(at + 6) if at + 6 < len(SKUS) else ""})
        else:
            return self.refuse(404, f"no {path}")
        # A page a zone.
        names = sorted(places)
        at = int(ask.get("pageToken") or 0)
        page = {"items": {names[at]: places[names[at]]}, **({"nextPageToken": str(at + 1)} if at + 1 < len(names) else {})}
        return self.answer(only(page, ask.get("fields", "")))


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
