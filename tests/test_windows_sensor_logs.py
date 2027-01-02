import os
import time

import pytest

from homemon.agent.windows import hardware_sensors
from homemon.agent.windows_sensor_logs import read_latest_sample


def test_latest_log_reports_real_units_and_ignores_partial_rows(tmp_path):
    old = tmp_path / "LibreHardwareMonitorLog-2027-01-01.csv"
    old.write_text("old log", encoding="utf-8")
    older = time.time() - 300
    os.utime(old, (older, older))
    log = tmp_path / "LibreHardwareMonitorLog-2027-01-02-1.csv"
    log.write_text(
        ",/amdcpu/0/temperature/0,/lpc/0/fan/0,/gpu-amd/0/temperature/0\n"
        'Time,"CPU (Tctl/Tdie)","Fan, Chassis","GPU Hot Spot"\n'
        "01/02/2027 14:00:01,55.5,860,68.2\n"
        "01/02/2027 14:00:06,57.5,910,70.2\n"
        "01/02/2027 14:00:11,59.1,9",
        encoding="utf-8",
    )
    specs = {}
    readings = {}
    hardware_sensors(
        specs,
        readings,
        read_latest_sample(tmp_path),
        source="LibreHardwareMonitor sensor log",
    )
    values = {
        reading.scope: (reading.value, reading.unit) for reading in readings.values()
    }
    assert values == {
        "CPU (Tctl/Tdie)": (57.5, "°C"),
        "Fan, Chassis": (910, "RPM"),
        "GPU Hot Spot": (70.2, "°C"),
    }


def test_reports_stale_provider_instead_of_repeating_old_values(tmp_path):
    log = tmp_path / "LibreHardwareMonitorLog-2027-01-01.csv"
    log.write_text(
        ",/lpc/0/fan/0\nTime,Fan\n01/01/2027 01:00:00,800\n", encoding="utf-8"
    )
    older = time.time() - 120
    os.utime(log, (older, older))
    with pytest.raises(ValueError, match="stale"):
        read_latest_sample(tmp_path)


def test_rejects_log_with_unmatched_columns(tmp_path):
    log = tmp_path / "LibreHardwareMonitorLog-2027-01-02.csv"
    log.write_text(
        ",/lpc/0/fan/0\nTime,Fan\n01/02/2027 01:00:00,800,600\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="incomplete"):
        read_latest_sample(tmp_path)
