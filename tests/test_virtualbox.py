import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

from homemon.agent import virtualbox

FIRST = "01010101-0101-0101-0101-010101010101"
SECOND = "02020202-0202-0202-0202-020202020202"
DISK = "03030303-0303-0303-0303-030303030303"


def test_vm_resources_are_attributed_and_deltas_reset(monkeypatch):
    monkeypatch.setenv("HOMEMON_VBOX_IDS", f"{FIRST},{SECOND}")
    running = {FIRST: True, SECOND: True}

    def query(command, uid, *args):
        if command == "showvminfo":
            state = "running" if running[uid] else "saved"
            return f'name="Guest {uid}"\nVMState="{state}"\ncpus=2\nmemory=2048\n"SATA-ImageUUID-0-0"="{DISK}"'
        if command == "showmediuminfo":
            return "Capacity: 8192 MBytes\nSize on disk: 1200 MBytes"
        if command == "debugvm":
            raise subprocess.CalledProcessError(1, "VBoxManage")
        return "Guest with spaces Net/Rate/Rx 400 B/s"

    host_processes = {}
    for uid, memory, cpu_delta in [(FIRST, 400, 2), (SECOND, 800, 1)]:
        proc = Mock()
        proc.create_time.return_value = 100
        proc.memory_info.return_value = SimpleNamespace(rss=memory * 1048576)
        proc.cpu_times.side_effect = [
            SimpleNamespace(user=u, system=0) for u in (5, 5 + cpu_delta, 1)
        ]
        proc.io_counters.side_effect = [
            SimpleNamespace(read_bytes=n, write_bytes=n) for n in (100, 500, 10)
        ]
        host_processes[uid] = proc
    monkeypatch.setattr(virtualbox, "processes", lambda _: host_processes)
    monkeypatch.setattr(virtualbox, "query", query)
    clock = iter((10, 10, 12, 12, 14))
    monkeypatch.setattr(
        virtualbox, "time", SimpleNamespace(monotonic=lambda: next(clock))
    )
    collector = virtualbox.VirtualBox()
    specs, readings = {}, {}

    def value(uid, key):
        return readings[f"vm.{uid}.{key}"].value

    collector.collect(specs, readings)
    assert value(FIRST, "cpu") is None
    assert value(FIRST, "ram") == 2048
    assert value(FIRST, "capacity") == 8192
    assert value(FIRST, "allocated") == 1200
    collector.collect(specs, readings)
    assert value(FIRST, "cpu") == 100
    assert value(SECOND, "cpu") == 50
    assert value(FIRST, "rss") == 400
    assert value(SECOND, "rss") == 800
    assert value(FIRST, "read") == 200
    assert value(FIRST, "rx") == 400
    assert value(FIRST, "tx") is None
    running[SECOND] = False
    host_processes.pop(SECOND)
    collector.collect(specs, readings)
    assert value(FIRST, "cpu") is None
    assert value(SECOND, "rss") is None
    assert value(SECOND, "vcpus") == 2
    assert specs[f"vm.{SECOND}.state"] == "saved"


def test_vbox_timeout_keeps_host_sample_usable(monkeypatch):
    monkeypatch.setenv("HOMEMON_VBOX_IDS", FIRST)
    monkeypatch.setattr(virtualbox, "processes", lambda _: {})
    monkeypatch.setattr(
        virtualbox,
        "query",
        Mock(side_effect=subprocess.TimeoutExpired("VBoxManage", 2)),
    )
    specs, readings = {}, {}
    virtualbox.VirtualBox().collect(specs, readings)
    assert specs[f"vm.{FIRST}.state"] == "unavailable"
    assert readings[f"vm.{FIRST}.cpu"].value is None
    assert readings[f"vm.{FIRST}.cpu"].reason


def test_public_device_counters_are_differenced_independently():
    adapter = "/Public/NetAdapter/0/BytesReceived"
    disk = "/Public/Storage/AHCI0/Port0/BytesRead"
    assert virtualbox.public_rates(
        {adapter: 100, disk: 200}, {adapter: 900, disk: 180}, 2
    ) == {"rx": 400}
    assert not virtualbox.public_rates(
        {adapter: 100}, {adapter: 900, "/Public/NetAdapter/1/BytesReceived": 400}, 2
    )
