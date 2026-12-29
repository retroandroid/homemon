from pathlib import Path
from unittest.mock import patch

import pytest

from homemon.agent.collectors import LinuxCollector, sensors
from homemon.agent.runner import Buffer, validate_url
from homemon.shared.schema import Reading, Sample


def sample():
    return Sample(boot_id="fixture", uptime_s=1, specs={}, readings={}, interfaces=[])


def test_durable_bounded_buffer(tmp_path):
    path = tmp_path / "queue.db"
    queue = Buffer(path, 2)
    first, second, third = sample(), sample(), sample()
    assert queue.add(first) == 0
    assert queue.add(second) == 0
    assert queue.add(third) == 1
    queue.close()
    queue = Buffer(path, 2)
    assert queue.depth() == 2
    rows = queue.pending()
    assert str(second.sample_id) in rows[0][1]
    queue.ack(rows[0][0])
    assert queue.depth() == 1
    queue.close()


def test_fixture_sensors(tmp_path):
    import shutil

    shutil.copytree(Path(__file__).parent / "fixtures/sys", tmp_path / "sys")
    readings = sensors(tmp_path / "sys")
    assert next(v.value for k, v in readings.items() if "temp1_input" in k) == 63.5
    assert next(v.value for k, v in readings.items() if "power1_average" in k) == 142.5
    assert next(v.value for k, v in readings.items() if "fan1_input" in k) == 1200


def test_counter_reset_does_not_make_negative_rates(tmp_path):
    collector = LinuxCollector(sys_root=tmp_path, proc_root=tmp_path)
    from collections import namedtuple

    counter = namedtuple(
        "Counter",
        "bytes_sent bytes_recv packets_sent packets_recv errin errout dropin dropout",
    )
    with (
        patch("homemon.agent.collectors.time.monotonic", side_effect=[5, 7, 9]),
        patch(
            "psutil.net_io_counters",
            side_effect=[
                {"eth0": counter(200, 100, 0, 0, 0, 0, 0, 0)},
                {"eth0": counter(500, 200, 0, 0, 0, 0, 0, 0)},
                {"eth0": counter(1, 1, 0, 0, 0, 0, 0, 0)},
            ],
        ),
    ):
        assert collector.collect().interfaces[0].rx_bytes_s is None
        rates = collector.collect().interfaces[0]
        assert rates.rx_bytes_s == 50 and rates.tx_bytes_s == 150
        assert collector.collect().interfaces[0].rx_bytes_s is None


def test_unavailable_requires_reason_and_tls():
    with pytest.raises(ValueError):
        Reading(unit="W", source="none")
    with pytest.raises(ValueError):
        validate_url("http://192.168.1.5")
    validate_url("https://monitor.example")
    validate_url("http://127.0.0.1:8000")


def test_missing_sensor_is_explicit_and_iw_is_read_only(tmp_path):
    from subprocess import CompletedProcess

    from homemon.agent.collectors import wifi_link

    with (
        patch("homemon.agent.collectors.shutil.which", return_value="/usr/sbin/iw"),
        patch(
            "homemon.agent.collectors.subprocess.run",
            return_value=CompletedProcess(
                [], 0, "signal: -55 dBm\n tx bitrate: 866.7 MBit/s\n"
            ),
        ) as query,
    ):
        assert wifi_link("wlan0")[:2] == (-55, 866.7)
        assert query.call_args.args[0] == ["/usr/sbin/iw", "dev", "wlan0", "link"]
    with patch("psutil.net_io_counters", return_value={}):
        sample = LinuxCollector(sys_root=tmp_path, proc_root=tmp_path).collect()
    assert sample.readings["gpu.utilization"].value is None
    assert sample.readings["gpu.utilization"].reason
    assert sample.readings["power.wall"].value is None


def test_rapl_power_is_delta_measured_and_reset_is_unavailable(tmp_path):
    domain = tmp_path / "class/powercap/intel-rapl:0"
    domain.mkdir(parents=True)
    (domain / "name").write_text("package-0")
    (domain / "energy_uj").write_text("1000000")
    collector = LinuxCollector(sys_root=tmp_path, proc_root=tmp_path)
    with (
        patch("psutil.net_io_counters", return_value={}),
        patch("homemon.agent.collectors.time.monotonic", side_effect=[10, 20, 30]),
    ):
        assert collector.collect().readings["cpu.power"].value is None
        (domain / "energy_uj").write_text("901000000")
        measured = collector.collect().readings["cpu.power"]
        assert measured.value == 90
        assert measured.kind == "measured"
        assert "not wall power" in measured.scope
        (domain / "energy_uj").write_text("100")
        reset = collector.collect().readings["cpu.power"]
        assert reset.value is None
        assert "reset or wrapped" in reset.reason


def test_sensor_units_for_board_and_power_supply(tmp_path):
    hw = tmp_path / "class/hwmon/hwmon0"
    hw.mkdir(parents=True)
    for name, value in {
        "name": "nct6798",
        "in0_input": "1200",
        "curr1_input": "1500",
        "pwm1": "128",
        "pwm1_enable": "1",
        "temp1_input": "38500",
        "temp1_label": "SYSTIN",
    }.items():
        (hw / name).write_text(value)
    supply = tmp_path / "class/power_supply/test-usb"
    supply.mkdir(parents=True)
    (supply / "type").write_text("USB")
    (supply / "power_now").write_text("12300000")
    (supply / "temp").write_text("285")
    readings = sensors(tmp_path)
    assert readings["sensor.nct6798.hwmon0.SYSTIN.temp1_input"].value == 38.5
    assert readings["sensor.nct6798.hwmon0.in0_input.in0_input"].value == 1.2
    assert readings["sensor.nct6798.hwmon0.curr1_input.curr1_input"].value == 1.5
    assert not any("enable" in key for key in readings)
    assert readings["supply.test-usb.power_now"].value == 12.3
    assert readings["supply.test-usb.temp"].value == 28.5
