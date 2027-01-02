from types import SimpleNamespace

from homemon.agent import windows
from homemon.agent.windows import WindowsCollector


def test_windows_reports_local_hardware_without_invented_temperatures(monkeypatch):
    psutil = windows.psutil
    disk = SimpleNamespace(percent=63.5, free=42000, total=120000)
    monkeypatch.setattr(psutil, "disk_usage", lambda _: disk)
    monkeypatch.setattr(
        psutil,
        "disk_partitions",
        lambda **_: [
            SimpleNamespace(mountpoint="D:\\", opts="rw,fixed"),
            SimpleNamespace(mountpoint="Y:\\", opts="rw,remote"),
        ],
    )
    monkeypatch.setattr(
        psutil, "cpu_percent", lambda **opts: [15, 40] if opts.get("percpu") else 25
    )
    monkeypatch.setattr(
        psutil,
        "sensors_battery",
        lambda: SimpleNamespace(percent=83, secsleft=4200, power_plugged=False),
    )
    monkeypatch.setattr(psutil, "net_io_counters", lambda **_: {})
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {})
    monkeypatch.setattr(
        windows,
        "windows_counters",
        lambda _: {
            "cpu": "AMD Ryzen",
            "board": {"Manufacturer": "Example", "Product": "Notebook"},
            "gpus": ["Example Radeon"],
            "engines": [
                {
                    "Name": "pid_4_luid_0x0_0x34_phys_0_eng_1_engtype_3D",
                    "UtilizationPercentage": 15,
                },
                {
                    "Name": "pid_5_luid_0x0_0x34_phys_0_eng_1_engtype_3D",
                    "UtilizationPercentage": 25,
                },
                {
                    "Name": "pid_5_luid_0x0_0x34_phys_0_eng_2_engtype_Copy",
                    "UtilizationPercentage": 4,
                },
            ],
        },
    )
    sample = WindowsCollector().collect()
    assert sample.specs["cpu"] == "AMD Ryzen"
    assert sample.specs["motherboard"] == "Example Notebook"
    assert sample.specs["battery.power"] == "On battery"
    assert sample.readings["supply.battery.capacity"].value == 83
    assert sample.readings["cpu.logical1.utilization"].value == 40
    assert sample.readings["storage.root.free"].value == 42000
    assert "D:\\" in sample.specs.values() and "Y:\\" not in sample.specs.values()
    assert (
        next(r.value for key, r in sample.readings.items() if key.startswith("gpu."))
        == 40
    )
    assert all(r.unit != "°C" for r in sample.readings.values())


def test_libre_hardware_monitor_preserves_component_and_sensor_name():
    specs = {}
    readings = {}
    windows.hardware_sensors(
        specs,
        readings,
        {
            "hardware": [
                {
                    "Identifier": "/amdgpu/0",
                    "Name": "Example Radeon",
                    "HardwareType": "GpuAmd",
                },
                {"Identifier": "/lpc/0", "Name": "Board", "HardwareType": "SuperIO"},
            ],
            "sensors": [
                {
                    "Identifier": "/amdgpu/0/temperature/0",
                    "Parent": "/amdgpu/0",
                    "Name": "GPU Hot Spot",
                    "SensorType": "Temperature",
                    "Value": 74,
                },
                {
                    "Identifier": "/lpc/0/fan/0",
                    "Parent": "/lpc/0",
                    "Name": "Chassis fan",
                    "SensorType": "Fan",
                    "Value": 810,
                },
                {
                    "Identifier": "/lpc/0/temperature/0",
                    "Parent": "/lpc/0",
                    "Name": "VRM",
                    "SensorType": "Temperature",
                    "Value": None,
                },
            ],
        },
    )
    assert len(readings) == 2
    assert any(
        key.startswith("fans.") and r.value == 810 for key, r in readings.items()
    )
    assert any(
        key.startswith("gpu.") and r.unit == "°C" and r.scope == "GPU Hot Spot"
        for key, r in readings.items()
    )
    assert list(specs.values()) == ["Example Radeon"]
