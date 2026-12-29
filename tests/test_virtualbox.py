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
        raise AssertionError(f"Unexpected VirtualBox command: {command}")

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
    assert value(FIRST, "rx") is None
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


def test_public_statistics_are_used_for_network_and_disk(monkeypatch):
    monkeypatch.setenv("HOMEMON_VBOX_IDS", FIRST)
    proc = Mock()
    proc.create_time.return_value = 100
    proc.memory_info.return_value = SimpleNamespace(rss=512 * 1048576)
    proc.cpu_times.return_value = SimpleNamespace(user=5, system=1)
    proc.io_counters.side_effect = virtualbox.psutil.AccessDenied()
    monkeypatch.setattr(virtualbox, "processes", lambda _: {FIRST: proc})
    stamps = iter((10, 10, 12, 12))
    monkeypatch.setattr(
        virtualbox, "time", SimpleNamespace(monotonic=lambda: next(stamps))
    )
    samples = iter((0, 1))

    def query(command, uid, *args):
        assert uid == FIRST
        if command == "showvminfo":
            return 'name="Guest"\nVMState="running"'
        assert command == "debugvm"
        assert args == ("statistics", "--pattern", "/Public/*")
        n = next(samples)
        return (
            "<Statistics>"
            + "\n".join(
                f'<Counter name="{path}" unit="bytes" c="{1000 + n * delta}"/>'
                for path, delta in [
                    ("/Public/Storage/AHCI0/Port0/BytesRead", 400),
                    ("/Public/Storage/AHCI0/Port0/BytesWritten", 600),
                    ("/Public/NetAdapter/0/BytesReceived", 800),
                    ("/Public/NetAdapter/0/BytesTransmitted", 1000),
                ]
            )
            + "</Statistics>"
        )

    monkeypatch.setattr(virtualbox, "query", query)
    collector = virtualbox.VirtualBox()
    specs, readings = {}, {}
    collector.collect(specs, readings)
    prefix = f"vm.{FIRST}."
    for key in ("read", "write", "rx", "tx"):
        assert readings[prefix + key].value is None
    collector.collect(specs, readings)
    for key, expected in {"read": 200, "write": 300, "rx": 400, "tx": 500}.items():
        assert readings[prefix + key].value == expected
        assert (
            readings[prefix + key].source == "VBoxManage debugvm public byte counters"
        )


def test_paused_inventory_never_contacts_virtualbox(monkeypatch, tmp_path):
    monkeypatch.setenv("HOMEMON_VBOX_IDS", FIRST)
    monkeypatch.setenv("HOMEMON_VBOX_POLL", "0")
    monkeypatch.setenv("VBOX_USER_HOME", str(tmp_path))
    (tmp_path / "VirtualBox.xml").write_text(
        f'<VirtualBox xmlns="urn:test"><MachineRegistry><MachineEntry uuid="{{{FIRST}}}"'
        ' src="VMs/Parallel guest.vbox"/></MachineRegistry></VirtualBox>'
    )
    query = Mock(side_effect=AssertionError("VBoxManage must stay disabled"))
    monkeypatch.setattr(virtualbox, "query", query)
    specs, readings = {}, {}
    virtualbox.VirtualBox().collect(specs, readings)
    prefix = f"vm.{FIRST}."
    assert specs[prefix + "name"] == "Parallel guest"
    assert specs[prefix + "state"] == "Polling paused"
    assert readings[prefix + "cpu"].value is None
    query.assert_not_called()


def test_aborted_management_query_is_not_retried(monkeypatch):
    monkeypatch.setenv("HOMEMON_VBOX_IDS", f"{FIRST},{SECOND}")
    monkeypatch.setenv("HOMEMON_VBOX_LIVE_IDS", FIRST)
    monkeypatch.setattr(virtualbox, "processes", lambda ids: {})
    query = Mock(
        side_effect=subprocess.CalledProcessError(
            1, "VBoxManage", stderr="VBoxManage: error: NS_ERROR_ABORT"
        )
    )
    monkeypatch.setattr(virtualbox, "query", query)
    collector = virtualbox.VirtualBox()
    specs, readings = {}, {}
    collector.collect(specs, readings)
    collector.collect(specs, readings)
    assert query.call_args_list == [(("showvminfo", FIRST, "--machinereadable"), {})]
    assert specs[f"vm.{FIRST}.state"] == "Polling paused"
    assert specs[f"vm.{SECOND}.state"] == "Polling paused"
