"""Host readings available to an unprivileged Windows application."""

import hashlib
import json
import math
import os
import platform
import re
import subprocess
import time
from pathlib import Path, PureWindowsPath
from typing import Any

import psutil

from homemon.agent.windows_sensor_logs import read_latest_sample, sensor_log_setting
from homemon.agent.workloads import object_list, object_value, run_query
from homemon.shared.schema import Interface, Reading, Sample

INVENTORY = r"""
$result.cpu = Get-CimInstance Win32_Processor -Property Name -OperationTimeoutSec 2 |
    Select-Object -First 1 -ExpandProperty Name
$result.board = Get-CimInstance Win32_BaseBoard -Property Manufacturer,Product -OperationTimeoutSec 2 |
    Select-Object -First 1 Manufacturer,Product
$result.gpus = @(Get-CimInstance Win32_VideoController -Property Name -OperationTimeoutSec 2 |
    Select-Object -First 8 -ExpandProperty Name)
"""
COUNTERS = r"""
$result.engines = @(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Property Name,UtilizationPercentage -OperationTimeoutSec 2 |
    Select-Object -First 2048 Name,UtilizationPercentage)
$result.hardware = @(Get-CimInstance -Namespace 'root\LibreHardwareMonitor' -ClassName Hardware -Property Identifier,Name,HardwareType -OperationTimeoutSec 2 |
    Select-Object -First 64 Identifier,Name,HardwareType)
if ($result.hardware.Count) {
    $result.sensors = @(Get-CimInstance -Namespace 'root\LibreHardwareMonitor' -ClassName Sensor -Property Name,Parent,Identifier,SensorType,Value -OperationTimeoutSec 2 |
        Select-Object -First 256 Name,Parent,Identifier,SensorType,Value)
}
"""


def windows_counters(include_inventory: bool) -> dict[str, Any]:
    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    executable = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not executable.is_file():
        return {}
    script = (
        "$ErrorActionPreference='SilentlyContinue'; "
        "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); $result=@{};\n"
        + (INVENTORY if include_inventory else "")
        + COUNTERS
        + "\nConvertTo-Json -InputObject $result -Compress -Depth 4"
    )
    try:
        return object_value(
            json.loads(
                run_query(
                    str(executable), "-NoProfile", "-NonInteractive", "-Command", script
                )
            )
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def numeric(value: object) -> float | None:
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        return float(value) if math.isfinite(value) else None
    return None


def reading(value: float, unit: str, source: str) -> Reading:
    return Reading(value=value, unit=unit, source=source)


def identifier(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def graphics_load(
    sample_specs: dict[str, str],
    readings: dict[str, Reading],
    engines: object,
    names: list[str],
) -> None:
    # The WDDM counters are per process and engine. Sum processes on each
    # engine, then take the busiest engine for each adapter.
    usage: dict[tuple[str, str], float] = {}
    for row in object_list(engines):
        match = re.search(
            r"_(luid_[\da-fx]+_[\da-fx]+_phys_\d+)_eng_(\d+)_engtype_",
            str(row.get("Name")),
            re.I,
        )
        value = numeric(row.get("UtilizationPercentage"))
        if match and value is not None and 0 <= value <= 100:
            key = (match[1], match[2])
            usage[key] = usage.get(key, 0) + value
    busiest: dict[str, float] = {}
    for (adapter, _), value in usage.items():
        busiest[adapter] = max(busiest.get(adapter, 0), min(value, 100))
    for index, (adapter, value) in enumerate(sorted(busiest.items()), 1):
        prefix = f"gpu.wddm{identifier(adapter)}"
        sample_specs[prefix] = (
            names[0]
            if len(busiest) == len(names) == 1
            else f"Windows graphics adapter {index}"
        )
        readings[prefix + ".utilization"] = reading(
            value, "%", "Windows WDDM GPU engine counters"
        )


SENSOR_UNITS = {
    "temperature": "°C",
    "fan": "RPM",
    "control": "%",
    "load": "%",
    "clock": "MHz",
    "voltage": "V",
    "current": "A",
    "power": "W",
}


def hardware_sensors(
    specs: dict[str, str],
    readings: dict[str, Reading],
    data: dict[str, Any],
    *,
    source: str = "LibreHardwareMonitor WMI",
) -> None:
    hardware = {
        str(row["Identifier"]): row
        for row in object_list(data.get("hardware"))
        if row.get("Identifier")
    }
    for row in object_list(data.get("sensors")):
        parent, identity = row.get("Parent"), row.get("Identifier")
        value = numeric(row.get("Value"))
        sensor = str(row.get("SensorType", "")).lower()
        unit = SENSOR_UNITS.get(sensor)
        if (
            not isinstance(parent, str)
            or not isinstance(identity, str)
            or value is None
            or unit is None
        ):
            continue
        component = hardware.get(parent, {})
        kind = str(component.get("HardwareType", "")).lower()
        label = re.sub(r"[.\x00-\x1f]+", " ", str(row.get("Name") or sensor))[:64]
        key = f"{label}_{identifier(identity)}"
        if kind.startswith("gpu"):
            prefix = f"gpu.sensor{identifier(parent)}"
            specs[prefix] = str(component.get("Name") or "Graphics")[:140]
        elif sensor in {"fan", "control"}:
            prefix = "fans"
        else:
            prefix = {
                "cpu": "cpu",
                "motherboard": "board",
                "superio": "board",
                "memory": "memory",
                "storage": f"storage.sensor{identifier(parent)}",
                "psu": "power",
                "battery": "supply.battery",
            }.get(kind, "hardware")
            if kind == "storage":
                specs[prefix] = str(component.get("Name") or "Storage")[:140]
            if re.search(r"\bvrm\b|voltage regulator", label, re.I):
                prefix = "vrm"
        readings[f"{prefix}.{key}"] = Reading(
            value=value,
            unit=unit,
            source=source,
            scope=label,
        )


class WindowsCollector:
    def __init__(self) -> None:
        self.previous: dict[str, tuple[int, int, float]] = {}
        self.previous_disk: tuple[int, int, float] | None = None
        self.inventory: dict[str, str] = {}
        self.adapters: list[str] = []
        self.inventory_at = float("-inf")
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None, percpu=True)

    def collect(self) -> Sample:
        now = time.monotonic()
        boot = psutil.boot_time()
        memory = psutil.virtual_memory()
        system_root = os.environ.get("SystemRoot", r"C:\Windows")
        system_drive = PureWindowsPath(system_root).anchor or "C:\\"
        disk = psutil.disk_usage(system_drive)
        freq = psutil.cpu_freq()
        readings = {
            "cpu.utilization": reading(
                psutil.cpu_percent(), "%", "Windows system times"
            ),
            "memory.utilization": reading(memory.percent, "%", "Windows memory status"),
            "memory.used": reading(memory.used, "bytes", "Windows memory status"),
            "memory.available": reading(
                memory.available, "bytes", "Windows memory status"
            ),
            "storage.root.utilization": reading(
                disk.percent, "%", "Windows drive usage"
            ),
            "storage.root.free": reading(disk.free, "bytes", "Windows drive usage"),
        }
        if freq and freq.current > 0:
            readings["cpu.clock"] = reading(
                freq.current, "MHz", "Windows CPU information"
            )
        for index, value in enumerate(psutil.cpu_percent(percpu=True)):
            readings[f"cpu.logical{index}.utilization"] = reading(
                value, "%", "Windows processor times"
            )

        inventory_due = now >= self.inventory_at
        counters = windows_counters(inventory_due)
        if inventory_due:
            self.inventory_at = now + 300
            if cpu := counters.get("cpu"):
                self.inventory["cpu"] = str(cpu).strip()[:140]
            board = object_value(counters.get("board"))
            model = " ".join(
                str(board.get(key) or "").strip() for key in ("Manufacturer", "Product")
            ).strip()
            if model:
                self.inventory["motherboard"] = model[:140]
            names = counters.get("gpus")
            if isinstance(names, list):
                self.adapters = [
                    name[:140]
                    for name in names
                    if isinstance(name, str) and name.strip()
                ]
        specs = {
            "hostname": platform.node(),
            "os": platform.platform(),
            "cpu": platform.processor(),
            "ram_bytes": str(memory.total),
            "root_storage_bytes": str(disk.total),
            **self.inventory,
        }
        if self.adapters:
            specs["graphics"] = ", ".join(self.adapters)
        hardware_sensors(specs, readings, counters)
        try:
            folder = sensor_log_setting().read_text(encoding="utf-8").strip()
            if not re.fullmatch(r"[a-zA-Z]:", PureWindowsPath(folder).drive):
                raise ValueError("Choose a local LibreHardwareMonitor app folder.")
            logged = read_latest_sample(Path(folder))
            hardware_sensors(
                specs, readings, logged, source="LibreHardwareMonitor sensor log"
            )
        except FileNotFoundError:
            pass
        except ValueError as exc:
            specs["monitor.sensors"] = str(exc)
        except (OSError, UnicodeError):
            specs["monitor.sensors"] = (
                "Could not read the selected LibreHardwareMonitor log folder."
            )
        graphics_load(specs, readings, counters.get("engines"), self.adapters)

        try:
            if battery := psutil.sensors_battery():
                if 0 <= battery.percent <= 100:
                    readings["supply.battery.capacity"] = reading(
                        battery.percent, "%", "Windows battery status"
                    )
                if battery.secsleft > 0:
                    readings["supply.battery.runtime"] = reading(
                        battery.secsleft, "s", "Windows battery status"
                    )
                if battery.power_plugged is not None:
                    specs["battery.power"] = (
                        "Plugged in" if battery.power_plugged else "On battery"
                    )
        except (OSError, psutil.Error):
            pass
        self.collect_storage(specs, readings, system_drive, now)

        fresh = {}
        interfaces = []
        stats = psutil.net_if_stats()
        for name, counter in psutil.net_io_counters(pernic=True, nowrap=False).items():
            link = stats.get(name)
            if link is not None and not link.isup:
                continue
            old = self.previous.get(name)
            rx = tx = None
            if (
                old
                and now > old[2]
                and counter.bytes_recv >= old[0]
                and counter.bytes_sent >= old[1]
            ):
                rx = (counter.bytes_recv - old[0]) / (now - old[2])
                tx = (counter.bytes_sent - old[1]) / (now - old[2])
            fresh[name] = (counter.bytes_recv, counter.bytes_sent, now)
            interfaces.append(
                Interface(
                    name=name,
                    rx_bytes=counter.bytes_recv,
                    tx_bytes=counter.bytes_sent,
                    rx_bytes_s=rx,
                    tx_bytes_s=tx,
                    speed_mbps=link.speed if link and link.speed > 0 else None,
                    details="Host interface counters include local traffic.",
                )
            )
        self.previous = fresh
        return Sample(
            boot_id=str(boot),
            uptime_s=max(0, time.time() - boot),
            specs=specs,
            readings=readings,
            interfaces=interfaces,
        )

    def collect_storage(
        self,
        specs: dict[str, str],
        readings: dict[str, Reading],
        system_drive: str,
        now: float,
    ) -> None:
        try:
            partitions = psutil.disk_partitions(all=False)
            for partition in partitions:
                drive = PureWindowsPath(partition.mountpoint).anchor
                if (
                    "fixed" not in partition.opts.split(",")
                    or not drive
                    or drive.casefold() == system_drive.casefold()
                ):
                    continue
                try:
                    usage = psutil.disk_usage(partition.mountpoint)
                except (OSError, psutil.Error):
                    continue
                prefix = f"storage.volume{identifier(partition.mountpoint.lower())}"
                specs[prefix] = partition.mountpoint
                readings[prefix + ".utilization"] = reading(
                    usage.percent, "%", "Windows drive usage"
                )
                readings[prefix + ".free"] = reading(
                    usage.free, "bytes", "Windows drive usage"
                )
        except (OSError, psutil.Error):
            pass
        try:
            counters = psutil.disk_io_counters(nowrap=False)
        except (OSError, psutil.Error):
            counters = None
        if counters is None:
            self.previous_disk = None
            return
        old = self.previous_disk
        self.previous_disk = (counters.read_bytes, counters.write_bytes, now)
        if old and now > old[2]:
            specs["storage.hostio"] = "All physical disks"
            for name, count, prior in (
                ("read_bytes_s", counters.read_bytes, old[0]),
                ("write_bytes_s", counters.write_bytes, old[1]),
            ):
                if count >= prior:
                    readings[f"storage.hostio.{name}"] = reading(
                        (count - prior) / (now - old[2]),
                        "B/s",
                        "Windows disk I/O counters",
                    )
