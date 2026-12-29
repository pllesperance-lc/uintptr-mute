"""Google Cloud, as the VMs view needs it: a project's Compute Engine VMs, what each runs, how
busy it is, who made it and what it costs an hour. It only reads, over Google's REST APIs, with
the access token gcloud gives. Standard library only.

Prices are Google's list prices, from the Cloud Billing catalog. Nothing here lists the machine
families: the catalog's own descriptions say what a price is for ("N2D AMD Custom Instance Core
running in Americas"), so a new family is priced the day the catalog has it. What is not priced
(a paid Linux licence, a local SSD, extended memory) leaves the estimate marked incomplete.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

Json = dict[str, Any]
Points = list[list[float]]  # [[epoch, value], …], oldest first

WAIT = 60  # seconds for gcloud, or for one answer of Google's
MINUTE = 60  # how often the graphs are measured, and so asked for
HOUR = 3600


class GoogleError(Exception):
    """Why Google, or gcloud, did not answer; `status` is HTTP's, 0 when it never came to that."""

    def __init__(self, why: str, status: int = 0) -> None:
        super().__init__(why)
        self.status = status


class Google:
    """Google's APIs, as gcloud's account. Used from several threads."""

    def __init__(self, gcloud: str, quota_project: str = "", base: str = "") -> None:
        self.gcloud, self.quota_project = gcloud, quota_project
        self.base = base.rstrip("/")  # the tests' stand-in, which has every API under one address
        self.lock = threading.Lock()
        self.token = ""

    def run_gcloud(self, *args: str) -> str:
        try:
            done = subprocess.run([self.gcloud, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=WAIT, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise GoogleError(f"gcloud did not run: {e}") from e
        if done.returncode:
            if "gcloud auth login" in done.stderr:
                raise GoogleError("gcloud is not signed in: run gcloud auth login")
            said = [line.strip() for line in done.stderr.splitlines() if line.strip()]
            raise GoogleError(f"gcloud {args[0]}: {said[0] if said else f'exit status {done.returncode}'}")
        return done.stdout.strip()

    def bearer(self, refused: str = "") -> str:
        """The access token; a new one when `refused` is the one we have."""
        with self.lock:
            if not self.token or self.token == refused:
                self.token = self.run_gcloud("auth", "print-access-token")
            return self.token

    def ask(self, service: str, path: str, params: Json | None = None, body: Json | None = None) -> Json:
        """One call: a GET, or a POST when it has a body."""
        host = f"{self.base}/{service}" if self.base else f"https://{service}.googleapis.com"
        url = f"{host}/{path}" + (f"?{urllib.parse.urlencode(params, doseq=True)}" if params else "")
        data = json.dumps(body).encode() if body is not None else None
        refused = ""
        while True:
            token = self.bearer(refused)
            headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
            if self.quota_project and service == "cloudbilling":
                headers["X-Goog-User-Project"] = self.quota_project
            try:
                with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=WAIT) as answer:
                    return json.load(answer)
            except urllib.error.HTTPError as e:
                if e.code == 401 and not refused:  # expired, or revoked since gcloud kept it
                    refused = token
                    continue
                raise GoogleError(f"{service}: {self.reason(e)}", e.code) from e
            except (OSError, ValueError, http.client.HTTPException) as e:
                raise GoogleError(f"{service}: {getattr(e, 'reason', None) or e or type(e).__name__}") from e

    @staticmethod
    def reason(e: urllib.error.HTTPError) -> str:
        try:
            return str(json.load(e)["error"]["message"])
        except (OSError, ValueError, KeyError, TypeError):
            return f"HTTP {e.code} {e.reason}"

    def pages(self, service: str, path: str, params: Json) -> Iterator[Json]:
        token = ""
        while True:
            page = self.ask(service, path, {**params, **({"pageToken": token} if token else {})})
            yield page
            token = page.get("nextPageToken") or ""
            if not token:
                return


def last(url: str) -> str:
    """The name a resource's URL ends with."""
    return url.rsplit("/", 1)[-1]


def after_projects(url: str) -> str:
    """A resource's URL without its host and version, which are not always written the same."""
    return url.partition("/projects/")[2]


def epoch(stamp: str | None) -> float | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------- what a VM runs

# An image's or a licence's name to the system's: "rocky-linux-9-optimized-gcp" is Rocky Linux 9.
SYSTEMS = {
    "windows-server": "Windows Server", "windows": "Windows", "debian": "Debian", "ubuntu": "Ubuntu",
    "ubuntu-pro": "Ubuntu Pro", "centos": "CentOS", "centos-stream": "CentOS Stream", "rhel": "RHEL",
    "rocky-linux": "Rocky Linux", "almalinux": "AlmaLinux", "sles": "SLES", "opensuse-leap": "openSUSE Leap",
    "fedora": "Fedora", "fedora-cloud": "Fedora", "fedora-coreos": "Fedora CoreOS", "freebsd": "FreeBSD",
    "cos": "Container-Optimized OS", "oracle-linux": "Oracle Linux", "arch-linux": "Arch Linux",
}
SYSTEM = re.compile(rf"(?:^|-)({'|'.join(sorted(SYSTEMS, key=len, reverse=True))})(?=-|$)(?:-[a-z]+)*(?:-(\d+))?")


def system(name: str) -> tuple[str, str]:
    """("Ubuntu", "24.04") for ubuntu-minimal-2404-noble-amd64; ("", "") for a name that says nothing."""
    m = SYSTEM.search(name.lower())
    if not m:
        return "", ""
    version = m[2] or ""
    if m[1].startswith("ubuntu") and len(version) == 4:
        version = f"{version[:2]}.{version[2:]}"
    return SYSTEMS[m[1]], version


def what_runs(licences: list[str], image: str, windows: bool) -> tuple[str, str]:
    """(platform, OS) of a VM, from its boot disk's licences, then its image's name: the first
    that gives a version, or else a system. A custom image that says neither goes by its name."""
    image = re.sub(r"-v\d{8}\w*$", "", image)  # the build's date
    named = [found for found in map(system, [*licences, image]) if found[0]]
    if windows:  # Google's own flag on the disk; a licence of another system does not overrule it
        named = [found for found in named if found[0].startswith("Windows")]
    name, version = next((found for found in named if found[1]), named[0] if named else ("", ""))
    platform = "Windows" if windows or name.startswith("Windows") else "FreeBSD" if name == "FreeBSD" else "Linux" if name else "?"
    return platform, f"{name} {version}".strip() or image or ("Windows" if windows else "?")


# ---------------------------------------------------------------- prices

PLACE = re.compile(r"\s+(?:running )?in\b.*$")
SPOT = re.compile(r"^Spot Preemptible | attached to Spot Preemptible VMs$")
MACHINE = re.compile(r"(.+?) (?:Instance )?(Core|Ram)")
FAMILY = re.compile(r"[a-z]+\d+[a-z]*")
# Families the catalog names by what they are for, and words that only describe one.
NAMED = {"Compute optimized": "c2", "Memory-optimized": "m1", "Custom": "n1 custom"}
DESCRIBES = {"AMD", "Arm", "Predefined", "Memory-optimized"}
# Types of a family that the catalog prices as one of its own.
APART = {"a3-megagpu": "a3plus", "a3-ultragpu": "a3ultra"}
FLAT = {"Micro Instance with burstable CPU": "f1-micro", "Small Instance with 1 VCPU": "g1-small"}
# Shared-core E2 machines show 2 vCPUs, and are billed for part of them.
BILLED_CPUS = {"e2-micro": 0.25, "e2-small": 0.5, "e2-medium": 1.0}
PERSISTENT = {"Storage": "pd-standard", "Balanced": "pd-balanced", "SSD backed": "pd-ssd", "Extreme": "pd-extreme"}
WINDOWS = re.compile(r"Licensing Fee for Windows Server (\d{4}(?: R2)?) Datacenter Edition (\(CPU cost\)|on VM|on g1-small)")
# An hour of one unit, by the catalog's unit: a month is 730 hours to Google.
UNITS = {"h": 1.0, "GiBy.h": 1.0, "GBy.h": 2**30 / 1e9, "GiBy.mo": 1 / 730, "mo": 1 / 730}
# Licences that cost nothing. One of another of Google's image projects is not priced here.
FREE = {"debian-cloud", "ubuntu-os-cloud", "centos-cloud", "rocky-linux-cloud", "almalinux-cloud", "fedora-cloud",
        "fedora-coreos-cloud", "cos-cloud", "opensuse-cloud", "oracle-linux-cloud", "freebsd-org-cloud-dev"}
# A Hyperdisk's speed is paid apart from its size, past what a Balanced one comes with.
SPEEDS = {"iops": "provisionedIops", "throughput": "provisionedThroughput"}
INCLUDED = {"iops": 3000, "throughput": 140}
HYPERDISK = re.compile(r"(Hyperdisk .+) (Capacity|IOPS|Throughput)", re.I)


def gpu_key(name: str) -> str:
    """One name for "Nvidia Tesla A100 80GB GPU" and nvidia-a100-80gb."""
    return "gpu " + " ".join(sorted(set(re.split(r"[\s-]+", name.lower())) - {"nvidia", "tesla", "gpu"}))


def price_key(description: str) -> str:
    """What a price of the catalog is for: "n2d core", "e2 custom ram", "spot gpu t4",
    "pd-balanced", "hyperdisk-ml throughput", "windows 2022"; "" for one a VM here has no use for."""
    what = PLACE.sub("", description)
    spot = "spot " if SPOT.search(what) else ""
    what = SPOT.sub("", what)
    if what in FLAT:
        return spot + FLAT[what]
    if what.endswith(" GPU"):
        return "" if " to " in what or what.startswith(("Reserved", "DWS")) else spot + gpu_key(what)
    if m := WINDOWS.fullmatch(what):
        return f"windows {m[1].lower()}{' shared' if m[2] == 'on g1-small' else ''}"
    if what.endswith(" PD Capacity"):
        kind = PERSISTENT.get(what.removeprefix("Regional ").removesuffix(" PD Capacity"), "")
        return ("regional " if what.startswith("Regional ") else "") + kind if kind else ""
    if m := HYPERDISK.fullmatch(what):
        return m[1].lower().replace(" ", "-") + ("" if m[2] == "Capacity" else f" {m[2].lower()}")
    m = MACHINE.fullmatch(what)
    if not m:
        return ""
    family = NAMED.get(m[1], "")
    if not family:
        first, *rest = m[1].split()
        family = first.lower() + (" custom" if "Custom" in rest else "")
        if not FAMILY.fullmatch(first.lower()) or set(rest) - DESCRIBES - {"Custom"}:
            return ""  # sole tenancy, reservations, extended memory…
    return f"{spot}{family} {m[2].lower()}"


def hourly_price(sku: Json) -> float | None:
    """A unit's price an hour, past the free tier a price can start with."""
    try:
        priced = sku["pricingInfo"][0]["pricingExpression"]
        unit = priced["tieredRates"][-1]["unitPrice"]
        return (int(unit.get("units") or 0) + unit.get("nanos", 0) / 1e9) * UNITS[priced["usageUnit"]]
    except (KeyError, IndexError, ValueError, TypeError):
        return None


class Prices:
    """The catalog, kept in a file, since it is 34,000 prices; read again once a week."""

    KEEP = 7 * 86400
    RETRY = 60

    def __init__(self, google: Google, cache: Path) -> None:
        self.google, self.cache = google, cache
        self.table: dict[str, list[list[Any]]] = {}  # price_key → [[regions, price an hour], …]
        self.note = ""
        self.fetched = 0.0
        try:
            kept = json.loads(cache.read_text())
            self.table, self.fetched = dict(kept["table"]), float(kept["fetched"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def due(self) -> bool:
        return time.time() - self.fetched > self.KEEP

    def fetch(self) -> None:
        table: dict[str, list[list[Any]]] = {}
        for page in self.google.pages("cloudbilling", "v1/services/6F81-5844-456A/skus", {"pageSize": 5000, "currencyCode": "USD"}):
            for sku in page.get("skus") or []:
                if (sku.get("category") or {}).get("usageType") not in ("OnDemand", "Preemptible"):
                    continue
                key, price = price_key(sku.get("description") or ""), hourly_price(sku)
                if key and price is not None:
                    table.setdefault(key, []).append([sku.get("serviceRegions") or [], price])
        if not table:
            raise GoogleError("the price catalog is empty")
        self.table, self.fetched = table, time.time()
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            part = self.cache.with_suffix(f".{os.getpid()}")
            part.write_text(json.dumps({"fetched": self.fetched, "table": table}))
            part.replace(self.cache)
        except OSError:
            pass  # read again next time

    def keep_fresh(self) -> None:
        """A thread's: the catalog when it is due, until it has it."""
        while True:
            if self.due():
                try:
                    self.fetch()
                    self.note = ""
                except GoogleError as e:
                    self.note = f"No prices yet: {e}" if not self.table else ""
                    time.sleep(self.RETRY)
                    continue
            time.sleep(HOUR)

    def of(self, key: str, region: str) -> float | None:
        return next((price for regions, price in self.table.get(key, []) if region in regions or "global" in regions), None)


def cost(vm: Json, prices: Prices) -> tuple[float, bool]:
    """(dollars an hour at list price, whether that is all of it). A stopped VM pays for its disks."""
    parts: list[float | None] = [None] if vm["paid_licence"] else []
    region, kind = vm["zone"].rpartition("-")[0], vm["machine_type"]
    spot = "spot " if vm["spot"] else ""
    if vm["running"]:
        flat = kind in FLAT.values()
        cpus = BILLED_CPUS.get(kind, vm["cpus"])
        if flat:
            parts.append(prices.of(spot + kind, region))
        elif cpus is None or vm["memory_gib"] is None:
            parts.append(None)
        else:
            words = kind.split("-")
            custom = "custom" in words
            family = "n1" if words[0] == "custom" else APART.get("-".join(words[:2]), words[0])
            for part, amount in (("core", cpus), ("ram", vm["memory_gib"])):
                price = prices.of(f"{spot}{family}{' custom' if custom else ''} {part}", region)
                parts.append(None if price is None else price * amount)
            if words[-1] == "ext":  # extended memory costs more than the rest
                parts.append(None)
        for gpu, count in vm["gpus"]:
            price = prices.of(spot + gpu_key(gpu), region)
            parts.append(None if price is None else price * count)
        if vm["windows_server"]:
            shared = flat or vm["shared_cpu"]
            price = prices.of(f"windows {vm['windows_server']}{' shared' if shared else ''}", "global")
            parts.append(None if price is None else price * (1 if shared else cpus or 1))
    for disk in vm["disks"]:
        for what, amount in (("", disk["size_gib"]), *((f" {speed}", more) for speed, more in disk["speeds"].items())):
            price = prices.of(("regional " if disk["regional"] else "") + disk["type"] + what, disk["region"])
            parts.append(None if price is None else price * amount)
    return sum(p for p in parts if p is not None), None not in parts


# ---------------------------------------------------------------- the VMs

VM_FIELDS = ("id,name,zone,machineType,status,creationTimestamp,lastStartTimestamp,labels,"
             "scheduling(provisioningModel,preemptible),guestAccelerators(acceleratorType,acceleratorCount),"
             "disks(boot,type,source,architecture,licenses,guestOsFeatures(type)),"
             "networkInterfaces(accessConfigs(natIP)),metadata(items(key,value))")
DISK_FIELDS = "selfLink,type,sizeGb,sourceImage,provisionedIops,provisionedThroughput"
# Cloud Monitoring's metrics: the hypervisor has every VM's CPU, but only sees the memory of a
# Linux VM on E2 (its balloon driver, in bytes); the Ops Agent, where it is, says a percentage.
CPU = 'metric.type="compute.googleapis.com/instance/cpu/utilization"'
BALLOON = 'metric.type="compute.googleapis.com/instance/memory/balloon/ram_used"'
AGENT = 'metric.type="agent.googleapis.com/memory/percent_used" AND metric.labels.state="used"'


def public_keys(pattern: str) -> set[str]:
    """The SSH public keys in the files `pattern` matches, as "type material", without comments."""
    keys = set()
    path = Path(pattern).expanduser()
    for file in path.parent.glob(path.name):
        try:
            lines = file.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        keys |= {" ".join(line.split()[:2]) for line in lines if len(line.split()) >= 2 and not line.startswith("#")}
    return keys


class Project:
    """A project's VMs, one poll() at a time."""

    def __init__(self, google: Google, name: str, every: bool = False, keys: set[str] | None = None) -> None:
        self.google, self.name, self.every, self.keys = google, name, every, keys or set()
        self.machines: dict[str, Json] = {}  # "<zone>/<type>" → its size, which does not change
        self.disks: dict[str, Json] = {}
        self.disks_at = 0.0
        self.graphs: dict[str, dict[str, Points]] = {}  # metric → instance id → points
        self.graphs_at = 0.0
        self.note = ""  # why there are no new graphs

    def compute(self, path: str, params: Json) -> Json:
        return self.google.ask("compute", f"compute/v1/projects/{urllib.parse.quote(self.name, safe='')}/{path}", params)

    def everywhere(self, kind: str, fields: str, where: str = "") -> list[Json]:
        """Every zone's and region's instances or disks."""
        params = {"fields": f"items/*/{kind}({fields}),nextPageToken", "maxResults": 500, "returnPartialSuccess": "true",
                  **({"filter": where} if where else {})}
        path = f"compute/v1/projects/{urllib.parse.quote(self.name, safe='')}/aggregated/{kind}"
        return [item for page in self.google.pages("compute", path, params)
                for place in (page.get("items") or {}).values() for item in place.get(kind) or []]

    def poll(self) -> list[Json]:
        """The VMs now. The disks and the graphs are asked for once a minute, or the disks
        sooner for a VM that has a new one."""
        found = self.everywhere("instances", VM_FIELDS, "" if self.every else 'status = "RUNNING"')
        used = {after_projects(d["source"]) for item in found for d in item.get("disks") or [] if d.get("source")}
        now = time.time()
        if used - set(self.disks) or now - self.disks_at >= MINUTE:
            self.disks = {after_projects(d["selfLink"]): d for d in self.everywhere("disks", DISK_FIELDS)}
            self.disks_at = now
        if now - self.graphs_at >= MINUTE:
            self.graphs_at = now  # a failure too: asked again in a minute, the last graphs shown meanwhile
            try:
                self.graphs = {metric: self.measured(metric, now) for metric in (CPU, BALLOON, AGENT)}
                self.note = ""
            except GoogleError as e:
                self.note = f"No new CPU and memory graphs: {e}"
        return sorted(map(self.vm, found), key=lambda vm: (not vm["running"], vm["name"]))

    def measured(self, metric: str, now: float) -> dict[str, Points]:
        """One metric's last hour, by instance."""
        stamp = "%Y-%m-%dT%H:%M:%SZ"
        until = datetime.fromtimestamp(now // MINUTE * MINUTE, timezone.utc)
        params = {"filter": metric, "interval.endTime": until.strftime(stamp),
                  "interval.startTime": datetime.fromtimestamp(until.timestamp() - HOUR, timezone.utc).strftime(stamp),
                  "fields": "timeSeries(resource/labels,points(interval/endTime,value)),nextPageToken", "pageSize": 100000}
        out: dict[str, Points] = {}
        for page in self.google.pages("monitoring", f"v3/projects/{urllib.parse.quote(self.name, safe='')}/timeSeries", params):
            for one in page.get("timeSeries") or []:
                points = out.setdefault(str(one["resource"]["labels"].get("instance_id")), [])
                for p in one.get("points") or []:
                    at, value = epoch(p["interval"]["endTime"]), p["value"]
                    if at is not None:
                        points.append([at, float(value.get("doubleValue", value.get("int64Value", 0)))])
        return {k: sorted(v) for k, v in out.items()}

    def machine(self, zone: str, kind: str) -> Json:
        key = f"{zone}/{kind}"
        if key not in self.machines:
            try:
                self.machines[key] = self.compute(f"zones/{zone}/machineTypes/{urllib.parse.quote(kind, safe='')}",
                                                  {"fields": "guestCpus,memoryMb,isSharedCpu,architecture"})
            except GoogleError:
                return {}  # shown without its size, and asked again at the next poll
        return self.machines[key]

    def disk(self, attached: Json) -> Json | None:
        """An attached disk's facts; None for a local SSD, which is no resource of its own."""
        path = after_projects(attached.get("source") or "")
        known = self.disks.get(path)
        if not known:
            return None
        place = path.split("/")  # <project>/zones/<zone>/disks/<name>, or regions/<region>
        regional = place[1] == "regions"
        kind = last(known.get("type") or "")
        # What its speed adds to its price: only what Google sells apart for that kind of disk.
        sold = {"hyperdisk-extreme": ("iops",), "hyperdisk-ml": ("throughput",), "hyperdisk-throughput": ("throughput",)}
        speeds = {speed: int(known.get(SPEEDS[speed]) or 0) - (INCLUDED[speed] if kind.startswith("hyperdisk-balanced") else 0)
                  for speed in sold.get(kind, SPEEDS if kind.startswith("hyperdisk") else ())}
        return {"type": kind, "size_gib": float(known.get("sizeGb") or 0), "regional": regional,
                "region": place[2] if regional else place[2].rpartition("-")[0],
                "speeds": {speed: more for speed, more in speeds.items() if more > 0},
                "image": re.sub(r"-v\d{8}\w*$", "", last(known.get("sourceImage") or ""))}

    def vm(self, item: Json) -> Json:
        zone, kind = last(item["zone"]), last(item["machineType"])
        machine = self.machine(zone, kind)
        attached = item.get("disks") or []
        boot = next((d for d in attached if d.get("boot")), {})
        booted = self.disks.get(after_projects(boot.get("source") or ""), {})
        licences = [after_projects(url).split("/") for d in attached for url in d.get("licenses") or []]
        names = [after_projects(url).split("/")[-1] for url in boot.get("licenses") or []]
        platform, runs = what_runs(names, last(booted.get("sourceImage") or ""),
                                   any(f.get("type") == "WINDOWS" for f in boot.get("guestOsFeatures") or []))
        server = next((re.search(r"windows-server-(\d{4})(-r2)?", name[-1]) for name in licences if name[0] == "windows-cloud"), None)
        started = epoch(item.get("lastStartTimestamp") or item.get("creationTimestamp"))
        disks = [self.disk(d) for d in attached]
        running, ident = item["status"] == "RUNNING", str(item["id"])
        memory = float(machine["memoryMb"]) / 1024 if machine.get("memoryMb") else None
        since = lambda metric: [p for p in self.graphs.get(metric, {}).get(ident, []) if p[0] > (started or 0)] if running else []
        used = [[t, v / 100] for t, v in since(AGENT)] or [[t, v / (memory * 2**30)] for t, v in since(BALLOON) if memory]
        metadata = {entry.get("key"): str(entry.get("value") or "") for entry in (item.get("metadata") or {}).get("items") or []}
        logins = (line.strip().partition(":") for line in metadata.get("ssh-keys", "").splitlines())
        scheduling = item.get("scheduling") or {}
        return {
            "id": ident, "name": item["name"], "zone": zone, "status": item["status"], "running": running,
            "labels": item.get("labels") or {}, "started": started if running else None,
            "machine_type": kind, "spot": scheduling.get("provisioningModel") == "SPOT" or bool(scheduling.get("preemptible")),
            "cpus": machine.get("guestCpus"), "memory_gib": memory, "shared_cpu": bool(machine.get("isSharedCpu")),
            "gpus": [[last(g["acceleratorType"]), int(g.get("acceleratorCount") or 1)] for g in item.get("guestAccelerators") or []],
            "platform": platform, "os": runs,
            "arch": (boot.get("architecture") or machine.get("architecture") or ("X86_64" if machine else "?")).lower(),
            "disks": [d for d in disks if d], "cpu": since(CPU), "mem": used,
            "ip": next((access["natIP"] for interface in item.get("networkInterfaces") or []
                        for access in interface.get("accessConfigs") or [] if access.get("natIP")), ""),
            # The user one of your keys logs in as, from "user:type material comment" lines.
            "ssh_user": next((user for user, _, key in logins if user and " ".join(key.split()[:2]) in self.keys), ""),
            # For cost(): the Windows Server version a licence is paid for, and what it cannot price.
            "windows_server": f"{server[1]}{' r2' if server[2] else ''}" if server else "",
            "paid_licence": None in disks or any(
                name[0].endswith("-cloud") and name[0] not in FREE and not (name[0] == "windows-cloud" and "server" in name[-1])
                for name in licences),
        }


def creator(google: Google, project: str, instance: str, days: int = 400) -> str:
    """The account that created a VM, from the project's Admin Activity audit log, which Google
    keeps 400 days; "" when it is not there. It can take 20 s."""
    since = datetime.fromtimestamp(time.time() - days * 86400, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {"resourceNames": [f"projects/{project}"], "orderBy": "timestamp desc", "pageSize": 1,
            "filter": f'logName="projects/{project}/logs/cloudaudit.googleapis.com%2Factivity" AND resource.type="gce_instance"'
                      f' AND resource.labels.instance_id="{instance}" AND protoPayload.methodName:"compute.instances.insert"'
                      f' AND timestamp>="{since}"'}
    while True:  # a page can be empty, with more of the log left to search
        page = google.ask("logging", "v2/entries:list", body=body)
        for entry in page.get("entries") or []:
            return str(((entry.get("protoPayload") or {}).get("authenticationInfo") or {}).get("principalEmail") or "")
        if not page.get("nextPageToken"):
            return ""
        body["pageToken"] = page["nextPageToken"]
