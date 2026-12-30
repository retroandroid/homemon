"""Explicit one-time firewall setup for a running desktop LAN listener."""

import os
import platform
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path

import psutil

from homemon.agent.desktop_host import PRIVATE_RANGES

POLKIT_AGENTS = (
    "/usr/lib/polkit-kde-authentication-agent-1",
    "/usr/libexec/polkit-kde-authentication-agent-1",
    "/usr/lib/policykit-1-gnome/polkit-gnome-authentication-agent-1",
    "/usr/libexec/polkit-gnome-authentication-agent-1",
    "/usr/libexec/polkit-mate-authentication-agent-1",
    "/usr/bin/lxqt-policykit-agent",
)


@dataclass(frozen=True)
class LanRule:
    interface: str
    address: IPv4Address
    subnet: IPv4Network
    port: int

    def __post_init__(self) -> None:
        if (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", self.interface)
            or not any(self.subnet.subnet_of(block) for block in PRIVATE_RANGES)
            or self.address not in self.subnet
            or not 1024 <= self.port <= 65535
        ):
            raise ValueError(
                "HomeMon can only allow its own port on a private local network."
            )

    def ufw_arguments(self) -> list[str]:
        return [
            "allow",
            "in",
            "on",
            self.interface,
            "from",
            str(self.subnet),
            "to",
            str(self.address),
            "port",
            str(self.port),
            "proto",
            "tcp",
        ]

    def windows_rule_name(self) -> str:
        return f"HomeMon-LAN-{self.address}-{self.subnet.network_address}-{self.subnet.prefixlen}-{self.port}"

    def windows_script(self) -> str:
        # Only parsed addresses and the numeric port are interpolated into this script.
        name = self.windows_rule_name()
        endpoint = (
            f"localip={self.address} remoteip={self.subnet} localport={self.port}"
        )
        return (
            "$ErrorActionPreference='Stop';"
            f"$address=Get-NetIPAddress -AddressFamily IPv4 -IPAddress '{self.address}';"
            "$profile=Get-NetConnectionProfile -InterfaceIndex $address.InterfaceIndex;"
            "if ($profile.NetworkCategory -ne 'Private') { exit 125 };"
            "$netsh=Join-Path ([Environment]::SystemDirectory) 'netsh.exe';"
            f"& $netsh advfirewall firewall show rule 'name={name}' | Out-Null;"
            "if ($LASTEXITCODE -eq 0) { exit 0 };"
            "try {"
            "$process=Start-Process -FilePath $netsh -Verb RunAs -WindowStyle Hidden "
            f"-ArgumentList 'advfirewall firewall add rule name={name} dir=in action=allow "
            f"protocol=TCP {endpoint} profile=private enable=yes edge=no' -PassThru -Wait;"
            "exit $process.ExitCode"
            "} catch {"
            "if ($_.Exception.NativeErrorCode -eq 1223 -or "
            "$_.Exception.InnerException.NativeErrorCode -eq 1223) { exit 126 };"
            "exit 1"
            "}"
        )


def ufw_enabled() -> bool:
    try:
        configuration = Path("/etc/ufw/ufw.conf").read_text()
    except OSError:
        return False
    return bool(re.search(r"^ENABLED\s*=\s*yes\s*$", configuration, re.MULTILINE))


def firewall_for(address: str, port: int) -> LanRule | None:
    system = platform.system()
    if not address or not (
        system == "Windows" or (system == "Linux" and ufw_enabled())
    ):
        return None
    for interface, entries in psutil.net_if_addrs().items():
        for entry in entries:
            if (
                entry.family != socket.AF_INET
                or entry.address != address
                or not entry.netmask
            ):
                continue
            try:
                network = IPv4Network((address, entry.netmask), strict=False)
                # Windows matches the network profile using the listening address.
                return LanRule(
                    interface if system == "Linux" else "Windows",
                    IPv4Address(address),
                    network,
                    port,
                )
            except ValueError:
                return None
    return None


def allow_local_devices(rule: LanRule) -> None:
    system = platform.system()
    if system == "Linux":
        pkexec = Path("/usr/bin/pkexec")
        ufw = next(
            (
                path
                for path in (Path("/usr/sbin/ufw"), Path("/usr/bin/ufw"))
                if path.is_file()
            ),
            None,
        )
        if ufw is None or not pkexec.is_file():
            raise ValueError(
                "This host needs UFW and a desktop authentication agent to show the approval prompt."
            )
        arguments = [
            str(pkexec),
            "--disable-internal-agent",
            str(ufw),
            *rule.ufw_arguments(),
        ]
    elif sys.platform == "win32":
        import ctypes

        directory = ctypes.create_unicode_buffer(32768)
        kernel32 = ctypes.windll.kernel32
        if not kernel32.GetSystemDirectoryW(directory, len(directory)):
            raise ValueError("Windows could not locate its firewall tools.")
        powershell = Path(directory.value) / "WindowsPowerShell/v1.0/powershell.exe"
        arguments = [
            str(powershell),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            rule.windows_script(),
        ]
    else:
        raise ValueError("HomeMon does not have a firewall prompt for this system.")

    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"LD_LIBRARY_PATH", "LD_PRELOAD"}
    }
    if system == "Linux":
        environment["LC_ALL"] = "C"

    def prompt() -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=120,
            env=environment,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )

    result = prompt()
    if (
        system == "Linux"
        and result.returncode == 127
        and b"no authentication agent" in result.stderr.lower()
    ):
        agent = next((path for path in POLKIT_AGENTS if Path(path).is_file()), None)
        if agent:
            session_agent = subprocess.Popen(
                [agent],
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                session_agent.wait(timeout=0.8)
            except subprocess.TimeoutExpired:
                pass
            result = prompt()
    if result.returncode == 126:
        raise ValueError("Firewall setup was canceled. You can try again.")
    if system == "Windows" and result.returncode == 125:
        raise ValueError(
            "Set this network to Private in Windows Settings, then try again."
        )
    if system == "Linux" and result.returncode == 127:
        raise ValueError(
            "The desktop could not show the administrator prompt. Check that a Polkit authentication agent is running."
        )
    if result.returncode:
        raise ValueError(
            "The system did not apply the firewall rule. Check your administrator permissions."
        )
