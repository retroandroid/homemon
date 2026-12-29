"""Read-only host-side VirtualBox sampling for explicitly selected UUIDs."""

import logging
import os
import re
import subprocess
import time
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree

import psutil

from homemon.shared.schema import Reading

Counters = tuple[float, float, float, int | None, int | None]


PUBLIC_PATH = r"/Public/(?:Storage/[^\s]+/(?:BytesRead|BytesWritten)|NetAdapter/\d+/(?:BytesReceived|BytesTransmitted))"
PUBLIC_COUNTER = re.compile(rf"^({PUBLIC_PATH})\s+(\d+)\s+bytes[ \t]*$", re.MULTILINE)
COUNTER_KEYS = {
    "BytesRead": "read",
    "BytesWritten": "write",
    "BytesReceived": "rx",
    "BytesTransmitted": "tx",
}

UNITS = {
    "vcpus": "vCPU",
    "ram": "MiB",
    "vram": "MiB",
    "capacity": "MiB",
    "allocated": "MiB",
    "cpu": "%",
    "rss": "MiB",
    "read": "B/s",
    "write": "B/s",
    "rx": "B/s",
    "tx": "B/s",
}


def parse_public_counters(output: str) -> dict[str, int]:
    if not output.lstrip().startswith("<"):
        return {path: int(value) for path, value in PUBLIC_COUNTER.findall(output)}
    try:
        stats = ElementTree.fromstring(output)
    except ElementTree.ParseError:
        return {}
    counters = {}
    for entry in stats.iter("Counter"):
        name, value = entry.get("name", ""), entry.get("c", "")
        if (
            entry.get("unit") == "bytes"
            and re.fullmatch(PUBLIC_PATH, name)
            and re.fullmatch(r"[0-9]{1,20}", value)
        ):
            counters[name] = int(value)
    return counters


def public_rates(
    old: dict[str, int], new: dict[str, int], elapsed: float
) -> dict[str, float]:
    rates: dict[str, float] = {}
    for suffix, key in COUNTER_KEYS.items():
        before = {p: n for p, n in old.items() if p.endswith("/" + suffix)}
        after = {p: n for p, n in new.items() if p.endswith("/" + suffix)}
        if (
            after
            and before.keys() == after.keys()
            and all(after[p] >= before[p] for p in after)
        ):
            rates[key] = sum(after[p] - before[p] for p in after) / elapsed
    return rates


def query(*args: str) -> str:
    return subprocess.run(
        ["VBoxManage", *args],
        check=True,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=2,
        env={**os.environ, "LC_ALL": "C"},
    ).stdout


def processes(ids: set[str]) -> dict[str, psutil.Process]:
    found = {}
    for proc in psutil.process_iter(["name"]):
        if proc.info["name"] not in {"VirtualBoxVM", "VBoxHeadless", "VBoxSDL"}:
            continue
        try:
            args = proc.cmdline()
            uid = str(UUID(args[args.index("--startvm") + 1]))
            if uid in ids:
                found[uid] = proc
        except (psutil.Error, OSError, ValueError, IndexError):
            continue
    return found


class VirtualBox:
    def __init__(self) -> None:
        self.ids: set[str] = set()
        for item in os.getenv("HOMEMON_VBOX_IDS", "").split(","):
            if not item.strip():
                continue
            try:
                self.ids.add(str(UUID(item.strip())))
            except ValueError:
                logging.getLogger(__name__).warning(
                    "Ignoring invalid VM UUID in HOMEMON_VBOX_IDS"
                )
        self.poll = os.getenv("HOMEMON_VBOX_POLL", "1") != "0"
        live_ids = os.getenv("HOMEMON_VBOX_LIVE_IDS")
        self.live_ids = (
            self.ids
            if live_ids is None
            else self.ids & {item.strip().lower() for item in live_ids.split(",")}
        )
        self.management_aborted = False
        self.previous: dict[str, Counters] = {}
        self.public_previous: dict[str, tuple[float, float, dict[str, int]]] = {}

    def collect_paused(
        self, specs: dict[str, str], readings: dict[str, Reading], ids: set[str]
    ) -> None:
        """Publish names from the local registry without contacting VBoxSVC."""
        config = Path(
            os.getenv("VBOX_USER_HOME")
            or Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
            / "VirtualBox"
        )
        names: dict[str, str] = {}
        try:
            registry = ElementTree.parse(config / "VirtualBox.xml")
            for machine in registry.findall(".//{*}MachineRegistry/{*}MachineEntry"):
                uid = machine.get("uuid", "").strip("{}").lower()
                source = machine.get("src", "")
                if uid in ids and source:
                    names[uid] = Path(source).stem
        except (OSError, ElementTree.ParseError):
            pass
        for uid in sorted(ids):
            prefix = f"vm.{uid}."
            specs[prefix + "name"] = names.get(uid, uid)
            specs[prefix + "state"] = "Polling paused"
            for key, unit in UNITS.items():
                readings[prefix + key] = Reading(
                    unit=unit,
                    source="VirtualBox registry",
                    scope="Virtual machine",
                    reason="VirtualBox live polling is paused",
                )

    def management_query(self, *args: str) -> str:
        if self.management_aborted:
            raise OSError("VirtualBox management queries are paused after an IPC abort")
        try:
            return query(*args)
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr or ""
            if "NS_ERROR_ABORT" in stderr or "NS_ERROR_CONNECTION_REFUSED" in stderr:
                self.management_aborted = True
                logging.getLogger(__name__).warning(
                    "Pausing VirtualBox management queries after an IPC abort"
                )
            raise

    def collect(self, specs: dict[str, str], readings: dict[str, Reading]) -> None:
        if not self.ids:
            return
        live = self.live_ids if self.poll and not self.management_aborted else set()
        paused = self.ids - live
        if paused:
            self.collect_paused(specs, readings, paused)
        if not live:
            return
        try:
            active = processes(live)
        except (psutil.Error, OSError):
            active = {}
        for uid in sorted(live):
            if self.management_aborted:
                self.collect_paused(specs, readings, {uid})
                continue
            prefix = f"vm.{uid}."
            try:
                info = dict(
                    (k.strip('"'), v.strip('"'))
                    for line in self.management_query(
                        "showvminfo", uid, "--machinereadable"
                    ).splitlines()
                    if "=" in line
                    for k, v in [line.split("=", 1)]
                )
            except (OSError, subprocess.SubprocessError):
                info = {}
            state = info.get("VMState", "unavailable")
            specs[prefix + "name"] = info.get("name", uid)
            specs[prefix + "state"] = state
            specs[prefix + "os"] = info.get("ostype", "Unavailable")
            specs[prefix + "adapters"] = (
                ", ".join(
                    f"{k} {v}"
                    for k, v in info.items()
                    if re.fullmatch(r"nic\d+", k) and v != "none"
                )
                or "None reported"
            )
            values: dict[str, float] = {}
            for field, key in [("vcpus", "cpus"), ("ram", "memory"), ("vram", "vram")]:
                if re.fullmatch(r"\d{1,12}", info.get(key, "")):
                    values[field] = float(info[key])
            disks = []
            media = {
                value
                for key, value in info.items()
                if "-ImageUUID-" in key
                and re.fullmatch(
                    r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", value
                )
                and UUID(value).int != 0
            }
            for medium in sorted(media):
                try:
                    raw = self.management_query("showmediuminfo", "disk", medium)
                except (OSError, subprocess.SubprocessError):
                    continue
                size = re.search(r"Capacity:\s+(\d+) MBytes", raw)
                used = re.search(r"Size on disk:\s+(\d+) MBytes", raw)
                if size and used:
                    disks.append((int(size[1]), int(used[1])))
            if media and len(disks) == len(media):
                values["capacity"] = sum(d[0] for d in disks)
                values["allocated"] = sum(d[1] for d in disks)
            previous = self.previous.pop(uid, None)
            proc = active.get(uid)
            if proc is not None and state in {"poweroff", "unavailable", "saved"}:
                specs[prefix + "state"] = (
                    "process active · VirtualBox state unconfirmed"
                )
            prior_public = self.public_previous.pop(uid, None)
            public_keys: set[str] = set()
            reason = (
                "VM state is " + state
                if state != "running"
                else "VM process inaccessible to this account"
            )
            if state == "running" or proc is not None:
                if proc:
                    try:
                        stamp = time.monotonic()
                        start = proc.create_time()
                        cpu = proc.cpu_times()
                        total = cpu.user + cpu.system
                        values["rss"] = proc.memory_info().rss / 1048576
                        try:
                            read: int | None
                            write: int | None
                            io = proc.io_counters()
                            read, write = io.read_bytes, io.write_bytes
                        except (psutil.Error, OSError):
                            read = write = None
                        self.previous[uid] = (stamp, start, total, read, write)
                        reason = "Waiting for two samples from the same process, or counter unavailable/reset"
                        if previous and previous[1] == start and stamp > previous[0]:
                            elapsed = stamp - previous[0]
                            for key, new, old in [
                                ("cpu", total, previous[2]),
                                ("read", read, previous[3]),
                                ("write", write, previous[4]),
                            ]:
                                if new is not None and old is not None and new >= old:
                                    values[key] = (
                                        (new - old)
                                        / elapsed
                                        * (100 if key == "cpu" else 1)
                                    )
                    except (psutil.Error, OSError):
                        pass
                if state == "running" and proc is not None:
                    try:
                        stats = self.management_query(
                            "debugvm", uid, "statistics", "--pattern", "/Public/*"
                        )
                        stamp = time.monotonic()
                        start = proc.create_time()
                        counters = parse_public_counters(stats)
                        self.public_previous[uid] = (stamp, start, counters)
                        if (
                            prior_public
                            and prior_public[1] == start
                            and stamp > prior_public[0]
                        ):
                            rates = public_rates(
                                prior_public[2], counters, stamp - prior_public[0]
                            )
                            values.update(rates)
                            public_keys.update(rates)
                    except (OSError, subprocess.SubprocessError, psutil.Error):
                        pass
            for key, unit in UNITS.items():
                why = reason
                source = "Linux process counters"
                scope = "VM process on host"
                if key in ("rx", "tx"):
                    source = "VBoxManage debugvm public byte counters"
                    scope = "VM virtual adapters"
                    if state == "running":
                        why = "Waiting for two adapter samples, or VirtualBox counters unavailable/reset"
                if key in ("vcpus", "ram", "vram", "capacity", "allocated"):
                    source = "VBoxManage"
                    scope = "VM configuration and accessible attached disk images"
                    why = "VirtualBox configuration or disk image inaccessible"
                if key in public_keys:
                    source = "VBoxManage debugvm public byte counters"
                    scope = (
                        "VM virtual adapters"
                        if key in ("rx", "tx")
                        else "VM virtual storage"
                    )
                if proc is not None and state != "running" and key in ("rx", "tx"):
                    why = "VirtualBox management service has not confirmed this VM is running"
                if not info:
                    why = "VBoxManage unavailable, unknown UUID or access denied"
                readings[prefix + key] = Reading(
                    value=values.get(key),
                    unit=unit,
                    scope=scope,
                    source=source,
                    reason=None if key in values else why,
                )
