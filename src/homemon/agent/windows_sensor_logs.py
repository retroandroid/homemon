"""Read the newest complete sample from LibreHardwareMonitor's local CSV logs."""

import csv
import math
import os
import re
import time
from pathlib import Path
from typing import Any

LOG_NAME = re.compile(r"LibreHardwareMonitorLog-\d{4}-\d{2}-\d{2}(?:-\d+)?\.csv", re.I)
MAX_ROW_BYTES = 256 * 1024
MAX_SAMPLE_AGE = 45

HARDWARE = {
    "amdcpu": ("cpu", "AMD processor"),
    "intelcpu": ("cpu", "Intel processor"),
    "gpu-amd": ("gpuamd", "AMD graphics"),
    "amdgpu": ("gpuamd", "AMD graphics"),
    "gpu-nvidia": ("gpunvidia", "NVIDIA graphics"),
    "nvidiagpu": ("gpunvidia", "NVIDIA graphics"),
    "gpu-intel": ("gpuintel", "Intel graphics"),
    "intelgpu": ("gpuintel", "Intel graphics"),
    "lpc": ("superio", "Board sensors"),
    "mainboard": ("motherboard", "Motherboard"),
    "motherboard": ("motherboard", "Motherboard"),
    "embeddedcontroller": ("superio", "Embedded controller"),
    "ram": ("memory", "Memory"),
    "memory": ("memory", "Memory"),
    "hdd": ("storage", "Drive"),
    "nvme": ("storage", "NVMe drive"),
    "battery": ("battery", "Battery"),
    "psu": ("psu", "Power supply"),
}


def sensor_log_setting() -> Path:
    return (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        / "HomeMon/sensor-log-folder.txt"
    )


def read_latest_sample(folder: Path) -> dict[str, Any]:
    # These files grow during logging. Read the header and a bounded tail only.
    paths = [
        (path.stat().st_mtime, path)
        for path in folder.iterdir()
        if LOG_NAME.fullmatch(path.name) and path.is_file()
    ]
    if not paths:
        raise ValueError(
            "Turn on Log Sensors in LibreHardwareMonitor and select its app folder."
        )
    _, newest = max(paths)
    with newest.open("rb") as stream:
        info = os.fstat(stream.fileno())
        if time.time() - info.st_mtime > MAX_SAMPLE_AGE:
            raise ValueError(
                "The LibreHardwareMonitor log is stale. Keep logging enabled at 5 seconds."
            )
        header = stream.readline(MAX_ROW_BYTES)
        labels = stream.readline(MAX_ROW_BYTES)
        start = max(stream.tell(), info.st_size - MAX_ROW_BYTES)
        stream.seek(start)
        tail = stream.read(MAX_ROW_BYTES)
    if start > len(header) + len(labels):
        tail = tail.partition(b"\n")[2]
    # A concurrent writer can leave a partial final row. Use the last full row.
    complete = tail.rpartition(b"\n")[0]
    if not complete:
        raise ValueError("Waiting for a complete LibreHardwareMonitor sample.")
    columns, names, values = (
        next(csv.reader([line.decode("utf-8-sig").rstrip("\r\n")]))
        for line in (header, labels, complete.rsplit(b"\n", 1)[-1])
    )
    if (
        not columns
        or columns[0]
        or not names
        or names[0] != "Time"
        or not (len(columns) == len(names) == len(values))
    ):
        raise ValueError("The LibreHardwareMonitor sample is incomplete.")
    hardware = {}
    sensors = []
    for identity, label, raw in zip(
        columns[1:513], names[1:513], values[1:513], strict=True
    ):
        parent, separator, index = identity.rpartition("/")
        parent, sensor_separator, sensor_type = parent.rpartition("/")
        if (
            not separator
            or not sensor_separator
            or not index.isdecimal()
            or not parent.startswith("/")
        ):
            continue
        try:
            value = float(raw)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        prefix = parent.split("/")[1].lower()
        kind, description = HARDWARE.get(prefix, ("", "Hardware sensor"))
        if prefix == "gpu" and parent.split("/")[-1] in {"amd", "intel", "nvidia"}:
            kind = "gpu"
        hardware[parent] = {
            "Identifier": parent,
            "Name": description,
            "HardwareType": kind,
        }
        sensors.append(
            {
                "Identifier": identity,
                "Parent": parent,
                "Name": label,
                "SensorType": sensor_type,
                "Value": value,
            }
        )
    return {"hardware": list(hardware.values()), "sensors": sensors}
