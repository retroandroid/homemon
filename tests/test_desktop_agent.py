from types import SimpleNamespace

import pytest

from homemon.agent import desktop, desktop_host, firewall, windows
from homemon.agent.desktop_host import DesktopHost


def test_firewall_prompt_uses_the_actual_lan_endpoint(monkeypatch):
    monkeypatch.setattr(firewall.platform, "system", lambda: "Linux")
    monkeypatch.setattr(firewall, "ufw_enabled", lambda: True)
    entry = SimpleNamespace(
        family=firewall.socket.AF_INET,
        address="192.168.68.111",
        netmask="255.255.255.0",
    )
    monkeypatch.setattr(firewall.psutil, "net_if_addrs", lambda: {"enp7s0": [entry]})
    rule = firewall.firewall_for(entry.address, 8443)
    assert rule is not None
    arguments = "allow in on enp7s0 from 192.168.68.0/24 to 192.168.68.111 port 8443 proto tcp".split()
    assert rule.ufw_arguments() == arguments
    calls = []
    monkeypatch.setattr(firewall.Path, "is_file", lambda _: True)

    def cancel(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=126)

    monkeypatch.setattr(firewall.subprocess, "run", cancel)
    with pytest.raises(ValueError, match="canceled"):
        firewall.allow_local_devices(rule)
    assert calls == [
        ["/usr/bin/pkexec", "--disable-internal-agent", "/usr/sbin/ufw", *arguments]
    ]

    script = rule.windows_script()
    assert "-Verb RunAs" in script
    assert "localip=192.168.68.111 remoteip=192.168.68.0/24 localport=8443" in script
    assert "profile=private enable=yes edge=no" in script
    assert "NetworkCategory -ne 'Private'" in script
    entry.netmask = "0.0.0.0"
    assert firewall.firewall_for(entry.address, 8443) is None


def test_docker_socket_permission_error_explains_action(monkeypatch, tmp_path):
    host = DesktopHost(tmp_path / "host", tmp_path / "bundle")
    message = "permission denied while trying to connect to the docker API at unix:///var/run/docker.sock"
    monkeypatch.setattr(
        desktop_host.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1, stdout="", stderr=message
        ),
    )
    with pytest.raises(ValueError, match="Your account cannot access Docker"):
        host._docker(["info"])
    assert (host.state / "docker-error.log").read_text() == message


def test_desktop_host_reuses_secrets_and_sets_lan_fingerprint(monkeypatch, tmp_path):
    host = DesktopHost(tmp_path / "host", tmp_path / "bundle")
    monkeypatch.setattr(host, "_check_engine", lambda: None)
    calls = []
    fingerprint = "a" * 64

    def compose(*args, **kwargs):
        calls.append(args)
        return f"{fingerprint}  /data/caddy/pki/authorities/local/root.crt"

    monkeypatch.setattr(host, "_compose", compose)
    local_url = host.start("", lambda _: None)
    settings = host._settings()
    assert settings["HOMEMON_PAIR_CA_SHA256"] == ""
    assert ("stop", "edge", "ingress") in calls

    assert host.start("192.168.1.10", lambda _: None) == local_url
    updated = host._settings()
    assert updated["HOMEMON_ADMIN_TOKEN"] == settings["HOMEMON_ADMIN_TOKEN"]
    assert updated["HOMEMON_PAIR_URL"] == "https://192.168.1.10:8443/pair"
    assert updated["HOMEMON_PAIR_CA_SHA256"] == fingerprint
    assert all("host-agent" not in command for command in calls)
    with pytest.raises(ValueError, match="private address"):
        host.start("8.8.8.8", lambda _: None)


def test_desktop_accepts_connection_code_and_legacy_join_text():
    code = "https://192.168.1.10:8443 " + "a" * 64
    assert desktop.parse_code(code) == ("https://192.168.1.10:8443", "a" * 64)
    assert desktop.parse_code("./join " + code) == desktop.parse_code(code)
    with pytest.raises(ValueError, match="connection code"):
        desktop.parse_code("https://192.168.1.10:8443 fake")


def test_linux_shortcut_launches_the_extracted_app_without_a_terminal(
    monkeypatch, tmp_path
):
    target = tmp_path / "HomeMon app" / "HomeMon-Agent"
    app_menu = tmp_path / "app-menu"
    desktop_folder = tmp_path / "Desktop"
    desktop_folder.mkdir()
    monkeypatch.setattr(desktop.sys, "frozen", True, raising=False)
    monkeypatch.setattr(desktop.sys, "executable", str(target))
    monkeypatch.setattr(desktop.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        desktop.subprocess, "check_output", lambda *a, **kw: str(desktop_folder)
    )
    monkeypatch.setenv("XDG_DATA_HOME", str(app_menu))
    launcher = app_menu / "applications" / "homemon-agent.desktop"
    desktop.create_shortcut()
    content = launcher.read_text()
    assert f'Exec="{target}"' in content
    assert "Terminal=false" in content
    assert (desktop_folder / launcher.name).read_text() == content


def test_windows_collector_reads_independent_resources(monkeypatch):
    psutil = windows.psutil
    monkeypatch.setattr(psutil, "boot_time", lambda: 10)
    monkeypatch.setattr(
        psutil, "cpu_percent", lambda **kw: [13.5] if kw.get("percpu") else 13.5
    )
    monkeypatch.setattr(
        psutil,
        "virtual_memory",
        lambda: SimpleNamespace(total=100, percent=20, used=20, available=80),
    )
    monkeypatch.setattr(
        psutil,
        "disk_usage",
        lambda _drive: SimpleNamespace(total=1000, percent=30, free=700),
    )
    monkeypatch.setattr(psutil, "cpu_freq", lambda: None)
    monkeypatch.setattr(
        psutil,
        "net_if_stats",
        lambda: {"Ethernet": SimpleNamespace(isup=True, speed=1000)},
    )
    times = iter((20, 30, 40))
    monkeypatch.setattr(
        windows, "time", SimpleNamespace(monotonic=lambda: next(times), time=lambda: 45)
    )
    samples = iter((100, 300, 50))

    def interface_counters(**_):
        received = next(samples)
        return {
            "Ethernet": SimpleNamespace(bytes_recv=received, bytes_sent=2 * received)
        }

    monkeypatch.setattr(psutil, "net_io_counters", interface_counters)
    collector = windows.WindowsCollector()
    sample = collector.collect()
    assert sample.readings["cpu.utilization"].value == 13.5
    assert sample.readings["memory.utilization"].value == 20
    assert sample.readings["storage.root.utilization"].value == 30
    assert "cpu.temperature" not in sample.readings
    assert sample.interfaces[0].rx_bytes_s is None
    measured = collector.collect().interfaces[0]
    assert (measured.rx_bytes_s, measured.tx_bytes_s) == (20, 40)
    assert collector.collect().interfaces[0].rx_bytes_s is None
