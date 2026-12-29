"""VMs: the VMs of a Google Cloud project, and those an extra program of yours adds.

Loaded when mute's config has a [plugins.vms] table (see README.md here). feed.py, beside this
file, asks Google and prints one JSON line per poll. It runs only while a page is looking (the
page asks GET /api/plugins/vms every few seconds while it shows the VMs) and stops
`idle_minutes` after: nobody needs the polls of a view nobody has open.
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from aiohttp import web

HERE = Path(__file__).resolve().parent
RETRY = 30  # seconds before a feed that died is started again
SETTINGS = {"project": "", "interval": 10, "all": False, "gcp": True, "extra": "", "ssh_keys": "", "account": "",
            "credentials": "", "quota_project": "", "gcloud": "", "idle_minutes": 5, "google": ""}
# Settings from when the feed ran lc_sensor's vmtop.py: let through, and without effect.
GONE = {"vmtop", "ssh", "utm", "utm_configs"}


def setup(plugin: Any) -> None:
    given = {k: v for k, v in plugin.config.items() if k not in GONE}
    if gone := sorted(GONE & set(plugin.config)):
        plugin.log.info("vms: %s in [plugins.vms] does nothing any more", ", ".join(gone))
    if unknown := sorted(set(given) - set(SETTINGS)):
        raise ValueError(f"[plugins.vms] has no setting {', '.join(unknown)}: see plugins/vms/README.md")
    feed = Feed(plugin, {**SETTINGS, **given})
    if not feed.config["gcp"] and not feed.extra:
        raise ValueError("[plugins.vms] has gcp = false and no extra program: that leaves nothing to show")
    plugin.page = {"title": "VMs"}
    plugin.route("GET", "", feed.get)
    plugin.task(feed.idle_loop)
    plugin.on_shutdown(lambda: feed.stop("mute is stopping"))


def expand(path: Any) -> str:
    return os.path.expanduser(str(path))


class Feed:
    def __init__(self, plugin: Any, config: dict[str, Any]) -> None:
        self.plugin, self.config, self.log = plugin, config, plugin.log
        self.proc: asyncio.subprocess.Process | None = None
        self.data: dict[str, Any] | None = None  # the last poll, kept after the feed stops
        self.error = ""  # why the feed stopped, until it polls again
        self.asked = 0.0  # monotonic time a page last asked
        self.retry_at = 0.0
        self.stopping = False
        self.stderr: list[str] = []
        self.idle = max(1.0, float(config["idle_minutes"])) * 60
        words = shlex.split(config["extra"]) if isinstance(config["extra"], str) else map(str, config["extra"])
        self.extra = [expand(word) for word in words]

    def command(self) -> list[str]:
        c = self.config
        cmd = [sys.executable, str(HERE / "feed.py"), "--interval", str(float(c["interval"])),
               "--prices", str(self.plugin.state_dir / "prices.json")]
        for key in ("project", "quota_project", "google"):
            if c[key]:
                cmd += [f"--{key.replace('_', '-')}", str(c[key])]
        for key in ("ssh_keys", "gcloud"):
            if c[key]:
                cmd += [f"--{key.replace('_', '-')}", expand(c[key])]
        if c["all"]:
            cmd.append("--all")
        if not c["gcp"]:
            cmd.append("--no-gcp")
        if self.extra:
            cmd += ["--extra", json.dumps(self.extra)]
        return cmd

    def environment(self) -> dict[str, str]:
        """mute's own, with what the config says of gcloud's account and credentials."""
        env = dict(os.environ)
        if self.config["account"]:
            env["CLOUDSDK_CORE_ACCOUNT"] = str(self.config["account"])
        if self.config["credentials"]:
            env["CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE"] = expand(self.config["credentials"])
        return env

    async def get(self, request: web.Request) -> web.Response:
        """The last poll. Asking is what keeps the feed running."""
        self.asked = time.monotonic()
        if self.proc is None and time.monotonic() >= self.retry_at:
            await self.start()
        state = "running" if self.proc and self.data else "starting" if self.proc else "stopped"
        retry = round(max(0.0, self.retry_at - time.monotonic())) if self.proc is None and self.error else 0
        return web.json_response({"state": state, "error": self.error, "data": self.data, "retry": retry})

    async def start(self) -> None:
        self.stderr = []
        try:
            # A poll is one line, ~2.5 KB a VM: past asyncio's 64 KB default with many VMs.
            proc = await asyncio.create_subprocess_exec(*self.command(), stdin=subprocess.DEVNULL,
                                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                        env=self.environment(), limit=16 * 1024 * 1024)
        except OSError as e:
            self.error = f"Could not start feed.py: {e}"
            self.retry_at = time.monotonic() + RETRY
            self.log.warning("vms: %s", self.error)
            return
        self.proc = proc
        self.log.info("vms: feed started (pid %d)", proc.pid)
        asyncio.create_task(self.follow(proc))

    async def follow(self, proc: asyncio.subprocess.Process) -> None:
        async def errors() -> None:
            assert proc.stderr
            async for raw in proc.stderr:
                text = raw.decode(errors="replace").rstrip()
                if text:
                    self.stderr = [*self.stderr[-19:], text]
                    self.log.info("vms: %s", text[:300])

        said = asyncio.create_task(errors())
        assert proc.stdout
        try:
            async for raw in proc.stdout:
                try:
                    data = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    self.data, self.error = data, ""
        except ValueError as e:  # a line past the limit
            self.log.warning("vms: %s", e)
            proc.kill()
        code = await proc.wait()
        try:
            await asyncio.wait_for(said, 5)
        except asyncio.TimeoutError:
            pass
        self.proc = None
        if self.stopping:
            self.stopping = False
            self.log.info("vms: feed stopped")
            return
        last = self.stderr[-1] if self.stderr else ""
        self.error = f"The feed stopped (exit status {code})" + (f": {last}" if last else "")
        self.retry_at = time.monotonic() + RETRY
        self.log.warning("vms: %s; trying again in %ds if a page still looks", self.error, RETRY)

    async def stop(self, why: str) -> None:
        proc = self.proc
        if proc is None or proc.returncode is not None:
            return
        self.stopping = True
        self.log.info("vms: stopping the feed: %s", why)
        proc.terminate()  # it has its extra program stop first
        try:
            await asyncio.wait_for(proc.wait(), 10)
        except asyncio.TimeoutError:
            proc.kill()

    async def idle_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            if self.proc is not None and time.monotonic() - self.asked > self.idle:
                await self.stop(f"no page has looked at the VMs for {self.idle / 60:g} min")
