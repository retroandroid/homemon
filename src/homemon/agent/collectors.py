"""Read-only Linux collectors. Optional adapters implement Collector without privileges."""

import math
import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Protocol

import psutil

from homemon.agent.virtualbox import VirtualBox
from homemon.shared.schema import Interface, Reading, Sample


class Collector(Protocol):
    def collect(self) -> Sample: ...


def read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return None


def sensors(root: Path) -> dict[str, Reading]:
    result: dict[str, Reading] = {}
    for hw in sorted((root / "class/hwmon").glob("hwmon*")):
        driver = read(hw / "name") or hw.name
        for pattern, unit, scale in [
            ("temp*_input", "°C", 1000),
            ("fan*_input", "RPM", 1),
            ("power*_average", "W", 1000000),
            ("power*_input", "W", 1000000),
            ("freq*_input", "MHz", 1000000),
            ("in*_input", "V", 1000),
            ("curr*_input", "A", 1000),
            ("energy*_input", "J", 1000000),
            ("humidity*_input", "% RH", 1000),
            ("pwm[0-9]*", "% duty", 2.55),
        ]:
            for path in sorted(hw.glob(pattern)):
                if pattern.startswith("pwm") and not re.fullmatch(r"pwm\d+", path.name):
                    continue
                raw = read(path)
                if raw is None:
                    continue
                label = (
                    read(
                        hw
                        / path.name.replace("_input", "_label").replace(
                            "_average", "_label"
                        )
                    )
                    or path.stem
                )
                try:
                    value = float(raw) / scale
                except ValueError:
                    continue
                if not math.isfinite(value):
                    continue
                result[f"sensor.{driver}.{hw.name}.{label}.{path.stem}"] = Reading(
                    value=value,
                    unit=unit,
                    source=str(path),
                    scope="component; sensor label from kernel",
                )
    for zone in sorted((root / "class/thermal").glob("thermal_zone*")):
        label = read(zone / "type") or zone.name
        raw_value = read(zone / "temp")
        if raw_value is not None and re.fullmatch(r"-?\d+", raw_value):
            result[f"sensor.thermal.{zone.name}.{label}.temp_input"] = Reading(
                value=int(raw_value) / 1000,
                unit="°C",
                source=str(zone / "temp"),
                scope="kernel thermal zone",
            )
    for supply in sorted((root / "class/power_supply").glob("*")):
        kind = read(supply / "type") or "Unknown"
        for name, unit, scale in [
            ("voltage_now", "V", 1000000),
            ("current_now", "A", 1000000),
            ("power_now", "W", 1000000),
            ("temp", "°C", 10),
            ("capacity", "%", 1),
        ]:
            path = supply / name
            raw_value = read(path)
            if raw_value is not None and re.fullmatch(r"-?\d+", raw_value):
                result[f"supply.{supply.name}.{name}"] = Reading(
                    value=int(raw_value) / scale,
                    unit=unit,
                    source=str(path),
                    scope=f"{kind} power supply entry reported by Linux",
                )
    return result


def wifi_link(name: str) -> tuple[float | None, float | None, str]:
    executable = shutil.which("iw")
    if not executable:
        return None, None, "iw unavailable; install iw for read-only Wi-Fi link queries"
    try:
        result = subprocess.run(
            [executable, "dev", name, "link"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None, None, "iw query denied, unsupported, or not a Wi-Fi interface"
    signal_match = re.search(r"signal:\s+(-?[\d.]+) dBm", result.stdout)
    rate_match = re.search(r"tx bitrate:\s+([\d.]+) MBit/s", result.stdout)
    return (
        float(signal_match[1]) if signal_match else None,
        float(rate_match[1]) if rate_match else None,
        "Wi-Fi not connected or driver did not expose the field",
    )


class LinuxCollector:
    def __init__(
        self, sys_root: Path = Path("/sys"), proc_root: Path = Path("/proc")
    ) -> None:
        self.sys_root = sys_root
        self.proc_root = proc_root
        self.previous: dict[str, tuple[int, int, float, str]] = {}
        self.vms = VirtualBox()
        self.disk_previous: dict[str, tuple[int, int, float]] = {}
        self.previous_energy: dict[str, tuple[float, float, str]] = {}
        psutil.cpu_percent(interval=None)  # prime delta measurement
        psutil.cpu_percent(interval=None, percpu=True)

    def collect(self) -> Sample:
        now = time.monotonic()
        boot = read(self.proc_root / "sys/kernel/random/boot_id") or str(
            psutil.boot_time()
        )
        memory = psutil.virtual_memory()
        disk = psutil.disk_usage("/")
        readings = {
            "cpu.utilization": Reading(
                value=psutil.cpu_percent(), unit="%", source="proc/stat"
            ),
            "memory.utilization": Reading(
                value=memory.percent, unit="%", source="proc/meminfo"
            ),
            "storage.root.utilization": Reading(
                value=disk.percent, unit="%", source="statvfs /"
            ),
            "power.wall": Reading(
                unit="W",
                source="none",
                reason="Requires an enrolled, authorized smart-plug adapter",
                scope="whole-device wall power",
            ),
            "cpu.power": Reading(
                unit="W",
                source="none",
                reason="No readable RAPL package energy counter; never inferred from TDP",
            ),
        }
        freq = psutil.cpu_freq()
        readings["cpu.clock"] = Reading(
            value=freq.current if freq else None,
            unit="MHz",
            source="cpufreq",
            reason=None if freq else "Kernel exposes no cpufreq reading",
        )
        readings.update(sensors(self.sys_root))
        for core, load in enumerate(psutil.cpu_percent(percpu=True)):
            readings[f"cpu.logical{core}.utilization"] = Reading(
                value=load,
                unit="%",
                source="proc/stat",
                scope="logical CPU",
            )
        for domain in sorted((self.sys_root / "class/powercap").glob("intel-rapl:*")):
            domain_name = read(domain / "name") or domain.name
            if not domain_name.startswith("package-"):
                continue
            raw_energy = read(domain / "energy_uj")
            if raw_energy is None:
                continue
            try:
                energy = float(raw_energy)
            except ValueError:
                continue
            old = self.previous_energy.get(str(domain))
            watts = None
            reason = "First energy reading; needs a second monotonic interval"
            if old and old[2] == boot and now > old[1]:
                if energy >= old[0]:
                    watts = (energy - old[0]) / 1000000 / (now - old[1])
                    reason = ""
                else:
                    reason = (
                        "Energy counter reset or wrapped; next valid delta required"
                    )
            self.previous_energy[str(domain)] = (energy, now, boot)
            readings[f"cpu.{domain_name}.power"] = Reading(
                value=watts,
                unit="W",
                source=str(domain / "energy_uj") + " delta / monotonic seconds",
                reason=reason or None,
                scope="CPU package average over collection interval; not wall power",
            )
            # Keep a useful canonical key for single-package desktop alert rules.
            if domain_name == "package-0":
                readings["cpu.power"] = readings[f"cpu.{domain_name}.power"]

        gpu_found = False
        specs = {
            "hostname": os.getenv("HOMEMON_HOST_NAME") or platform.node(),
            "os": platform.platform(),
            "cpu": platform.processor() or "See /proc/cpuinfo",
            "ram_bytes": str(memory.total),
            "root_storage_bytes": str(disk.total),
        }
        dmi = self.sys_root / "class/dmi/id"
        board = " ".join(
            part
            for field in ("board_vendor", "board_name")
            if (part := read(dmi / field))
        )
        if board:
            specs["motherboard"] = board
        for hw in sorted((self.sys_root / "class/hwmon").glob("hwmon*")):
            driver = read(hw / "name")
            if driver:
                node = (hw / "device").resolve()
                cards = sorted(node.glob("drm/card[0-9]*"))
                if cards:
                    specs[f"sensor.{driver}.{hw.name}"] = cards[0].name
                elif driver == "nvme":
                    namespaces = sorted(node.glob("nvme*n[0-9]*"))
                    if namespaces:
                        specs[f"sensor.{driver}.{hw.name}"] = namespaces[0].name
        cpuinfo = read(self.proc_root / "cpuinfo") or ""
        specs["cpu"] = next(
            (
                line.split(":", 1)[1].strip()
                for line in cpuinfo.splitlines()
                if line.startswith("model name")
            ),
            specs["cpu"],
        )
        for card in sorted((self.sys_root / "class/drm").glob("card[0-9]*")):
            device = card / "device"
            if read(device / "vendor") != "0x1002":
                continue
            gpu_found = True
            specs[f"gpu.{card.name}"] = (
                f"AMD PCI ID {read(device / 'device')}; driver={device.joinpath('driver').resolve().name if device.joinpath('driver').exists() else 'unavailable'}"
            )
            for filename, key, unit, scale in [
                ("gpu_busy_percent", "utilization", "%", 1),
                ("mem_info_vram_used", "vram_used", "bytes", 1),
                ("mem_info_vram_total", "vram_total", "bytes", 1),
            ]:
                raw = read(device / filename)
                try:
                    value = float(raw) / scale if raw is not None else None
                except ValueError:
                    value = None
                readings[f"gpu.{card.name}.{key}"] = Reading(
                    value=value,
                    unit=unit,
                    source=str(device / filename),
                    reason="Driver did not expose an accessible reading"
                    if value is None
                    else None,
                )
            clock = read(device / "pp_dpm_sclk")
            active = next(
                (
                    line.split(":", 1)[-1].split("Mhz")[0].strip()
                    for line in (clock or "").splitlines()
                    if "*" in line
                ),
                None,
            )
            try:
                mhz = float(active) if active else None
            except ValueError:
                mhz = None
            readings[f"gpu.{card.name}.clock"] = Reading(
                value=mhz,
                unit="MHz",
                source="amdgpu pp_dpm_sclk (read only)",
                reason=None if mhz is not None else "Active DPM clock unavailable",
            )
        if not gpu_found:
            readings["gpu.utilization"] = Reading(
                unit="%",
                source="sysfs",
                reason="No accessible AMD GPU; NVIDIA/Windows adapters not implemented",
            )
        disk_stats = psutil.disk_io_counters(perdisk=True, nowrap=False) or {}
        current_disks = {}
        for block in sorted((self.sys_root / "block").glob("*")):
            if block.name.startswith(("loop", "ram", "zram")):
                continue
            specs[f"storage.{block.name}"] = (
                f"model={read(block / 'device/model') or 'unavailable'}; sectors_512B={read(block / 'size') or 'unavailable'}"
            )
            disk_counters = disk_stats.get(block.name)
            disk_prior = self.disk_previous.get(block.name)
            if disk_counters is None:
                continue
            current_disks[block.name] = (
                disk_counters.read_bytes,
                disk_counters.write_bytes,
                now,
            )
            for index, (direction, count) in enumerate(
                (
                    ("read", disk_counters.read_bytes),
                    ("write", disk_counters.write_bytes),
                )
            ):
                disk_rate = None
                if disk_prior and now > disk_prior[2] and count >= disk_prior[index]:
                    disk_rate = (count - disk_prior[index]) / (now - disk_prior[2])
                readings[f"storage.{block.name}.{direction}_bytes_s"] = Reading(
                    value=disk_rate,
                    unit="B/s",
                    source="proc/diskstats",
                    scope="block device",
                    reason="Waiting for a second valid sample"
                    if disk_rate is None
                    else None,
                )
        self.disk_previous = current_disks
        if not any(
            key.startswith("sensor.coretemp.") or key.startswith("sensor.k10temp.")
            for key in readings
        ):
            readings["cpu.temperature"] = Reading(
                unit="°C",
                source="sysfs hwmon",
                reason="No readable coretemp/k10temp sensor exposed",
            )
        interfaces = []
        try:
            stats = psutil.net_if_stats()
        except (OSError, psutil.Error):
            stats = {}
        for name, counters in psutil.net_io_counters(pernic=True, nowrap=False).items():
            if name == "lo":
                continue
            previous = self.previous.get(name)
            rx_rate = tx_rate = None
            if (
                previous
                and previous[3] == boot
                and now > previous[2]
                and counters.bytes_recv >= previous[0]
                and counters.bytes_sent >= previous[1]
            ):
                rx_rate = (counters.bytes_recv - previous[0]) / (now - previous[2])
                tx_rate = (counters.bytes_sent - previous[1]) / (now - previous[2])
            self.previous[name] = (counters.bytes_recv, counters.bytes_sent, now, boot)
            signal = None
            wireless = read(self.proc_root / "net/wireless") or ""
            for line in wireless.splitlines()[2:]:
                parts = line.split()
                if parts and parts[0].rstrip(":") == name:
                    try:
                        raw_signal = float(parts[3].rstrip("."))
                        signal = raw_signal if -127 <= raw_signal <= 0 else None
                    except (IndexError, ValueError):
                        pass
            speed = (
                stats[name].speed if name in stats and stats[name].speed > 0 else None
            )
            driver_path = self.sys_root / "class/net" / name / "device/driver"
            driver_name = (
                driver_path.resolve().name if driver_path.exists() else "unavailable"
            )
            specs[f"network.{name}"] = (
                f"driver={driver_name}; MAC={read(self.sys_root / 'class/net' / name / 'address') or 'unavailable'}"
            )
            iw_signal, wifi_speed, wifi_reason = wifi_link(name)
            if iw_signal is not None:
                signal = iw_signal
            interfaces.append(
                Interface(
                    name=name,
                    rx_bytes=counters.bytes_recv,
                    tx_bytes=counters.bytes_sent,
                    rx_bytes_s=rx_rate,
                    tx_bytes_s=tx_rate,
                    speed_mbps=speed,
                    wifi_signal_dbm=signal,
                    wifi_link_mbps=wifi_speed,
                    unavailable={
                        **(
                            {
                                "speed_mbps": "Interface query denied or driver exposes no link speed"
                            }
                            if speed is None
                            else {}
                        ),
                        **({"wifi_signal_dbm": wifi_reason} if signal is None else {}),
                        **(
                            {"wifi_link_mbps": wifi_reason}
                            if wifi_speed is None
                            else {}
                        ),
                        **(
                            {
                                "rates": "First sample, boot changed, or interface counter reset"
                            }
                            if rx_rate is None
                            else {}
                        ),
                    },
                    details="Host interface counters include LAN, VPN and virtual traffic; summing interfaces may double-count. Wi-Fi TX link speed is negotiated PHY rate, not actual throughput.",
                )
            )
        self.vms.collect(specs, readings)
        return Sample(
            boot_id=boot,
            uptime_s=max(0, time.time() - psutil.boot_time()),
            specs=specs,
            readings=readings,
            interfaces=interfaces,
        )
