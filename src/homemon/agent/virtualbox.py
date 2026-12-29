"""Read-only host-side VirtualBox sampling for explicitly selected UUIDs."""

import logging
import os
import re
import subprocess
import time
from uuid import UUID

import psutil

from homemon.shared.schema import Reading

Counters = tuple[float, float, float, int | None, int | None]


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
        self.previous: dict[str, Counters] = {}

    def collect(self, specs: dict[str, str], readings: dict[str, Reading]) -> None:
        if not self.ids:
            return
        try:
            active = processes(self.ids)
        except (psutil.Error, OSError):
            active = {}
        for uid in sorted(self.ids):
            prefix = f"vm.{uid}."
            try:
                info = dict(
                    (k.strip('"'), v.strip('"'))
                    for line in query(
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
            fields = {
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
                    raw = query("showmediuminfo", "disk", medium)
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
            reason = (
                "VM state is " + state
                if state != "running"
                else "VM process inaccessible to this account"
            )
            if state == "running":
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
                try:
                    rates = query("metrics", "query", uid, "Net/Rate/Rx,Net/Rate/Tx")
                    for direction, number in re.findall(
                        r"Net/Rate/(Rx|Tx)\s+([0-9]+(?:\.[0-9]+)?)\s+B/s\b", rates
                    ):
                        values[direction.lower()] = float(number)
                except (OSError, subprocess.SubprocessError):
                    pass
            for key, unit in fields.items():
                why = reason
                source = "Linux process counters"
                scope = "VM process on host"
                if key in ("rx", "tx"):
                    source = "VBoxManage metrics query"
                    scope = "VM virtual adapters"
                    if state == "running":
                        why = "No enabled VirtualBox network rate in B/s"
                if key in ("vcpus", "ram", "vram", "capacity", "allocated"):
                    source = "VBoxManage"
                    scope = "VM configuration and accessible attached disk images"
                    why = "VirtualBox configuration or disk image inaccessible"
                if not info:
                    why = "VBoxManage unavailable, unknown UUID or access denied"
                readings[prefix + key] = Reading(
                    value=values.get(key),
                    unit=unit,
                    scope=scope,
                    source=source,
                    reason=None if key in values else why,
                )
