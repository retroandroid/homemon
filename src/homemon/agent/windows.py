"""Host readings available to an unprivileged Windows application."""

import os
import platform
import time
from pathlib import Path

import psutil

from homemon.shared.schema import Interface, Reading, Sample


class WindowsCollector:
    def __init__(self) -> None:
        self.previous: dict[str, tuple[int, int, float]] = {}
        psutil.cpu_percent(interval=None)

    def collect(self) -> Sample:
        now = time.monotonic()
        boot = psutil.boot_time()
        memory = psutil.virtual_memory()
        system_root = os.environ.get("SystemRoot")
        system_drive = Path(system_root).anchor if system_root else Path.home().anchor
        disk = psutil.disk_usage(system_drive)
        freq = psutil.cpu_freq()
        readings = {
            "cpu.utilization": Reading(
                value=psutil.cpu_percent(), unit="%", source="Windows system times"
            ),
            "memory.utilization": Reading(
                value=memory.percent, unit="%", source="Windows memory status"
            ),
            "storage.root.utilization": Reading(
                value=disk.percent, unit="%", source="Windows drive usage"
            ),
            "cpu.clock": Reading(
                value=freq.current if freq else None,
                unit="MHz",
                source="Windows CPU information",
                reason=None if freq else "Clock not exposed",
            ),
            "cpu.temperature": Reading(
                unit="°C",
                source="Windows",
                reason="CPU temperature requires a supported hardware sensor provider",
            ),
        }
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
            specs={
                "hostname": platform.node(),
                "os": platform.platform(),
                "cpu": platform.processor(),
                "ram_bytes": str(memory.total),
                "root_storage_bytes": str(disk.total),
            },
            readings=readings,
            interfaces=interfaces,
        )
