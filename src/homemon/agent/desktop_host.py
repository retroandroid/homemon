"""Start the bundled server with a local Docker engine and report native host data."""

import ipaddress
import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from threading import Event
from uuid import UUID

import httpx
import psutil

from homemon.agent.local_host import enroll
from homemon.agent.pairing import store
from homemon.agent.runner import run

PRIVATE_RANGES = tuple(
    ipaddress.IPv4Network(block)
    for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def private_address(address: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(ip in block for block in PRIVATE_RANGES)


def lan_addresses() -> list[str]:
    addresses = {
        entry.address
        for interface in psutil.net_if_addrs().values()
        for entry in interface
        if entry.family == socket.AF_INET and private_address(entry.address)
    }
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        try:
            route.connect(
                ("1.1.1.1", 53)
            )  # Select an interface without sending a packet.
            preferred = route.getsockname()[0]
        except OSError:
            preferred = ""
    return sorted(addresses, key=lambda address: (address != preferred, address))


def available_port(preferred: int) -> int:
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", preferred))
        except OSError:
            listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


class DesktopHost:
    def __init__(self, state: Path, bundle: Path) -> None:
        self.state = state
        self.bundle = bundle
        self.image = "homemon-desktop:local"
        self.env_file = state / "settings.env"
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("COMPOSE_", "HOMEMON_"))
            and key not in {"POSTGRES_PASSWORD", "GRAFANA_PASSWORD", "LD_LIBRARY_PATH"}
        }

    def _docker(self, args: list[str], timeout: int = 30) -> str:
        try:
            result = subprocess.run(
                ["docker", *args],
                env=self.env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except FileNotFoundError as exc:
            raise ValueError("Install Docker with Compose to host HomeMon.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ValueError(
                "Docker took too long. Open Docker and try again."
            ) from exc
        if result.returncode:
            message = result.stderr.strip() or result.stdout.strip()
            for secret in self._settings().values():
                if len(secret) > 24:
                    message = message.replace(secret, "[redacted]")
            store(self.state / "docker-error.log", message.encode("utf-8"))
            detail = message.lower()
            if args[0] == "info":
                if "permission denied" in detail and "unix://" in detail:
                    raise ValueError(
                        "Your account cannot access Docker. Ask your administrator to "
                        "enable Docker access, then sign out and sign back in."
                    )
                if "access is denied" in detail and "npipe://" in detail:
                    raise ValueError(
                        "Your account cannot access Docker Desktop. Check Docker "
                        "Desktop permissions and reopen HomeMon."
                    )
                if "cannot connect to the docker daemon" in detail:
                    raise ValueError("Start Docker, then click Start server again.")
            raise ValueError(
                f"Docker could not finish. See {self.state / 'docker-error.log'}"
            )
        return result.stdout.strip()

    def _settings(self) -> dict[str, str]:
        if not self.env_file.is_file():
            return {}
        return dict(
            line.split("=", 1) for line in self.env_file.read_text().splitlines()
        )

    def _check_engine(self) -> None:
        endpoint = self.env.get("DOCKER_HOST") or self._docker(
            ["context", "inspect", "--format", '{{(index .Endpoints "docker").Host}}']
        )
        if not endpoint.startswith(("unix://", "npipe://")):
            raise ValueError("Select a local Docker engine to host HomeMon.")
        if self._docker(["info", "--format", "{{.OSType}}"]) != "linux":
            raise ValueError("Switch Docker to Linux containers, then try again.")
        self._docker(["compose", "version"])

    def _compose(self, *args: str, timeout: int = 30) -> str:
        bundle_id = self.bundle.joinpath("version").read_text().strip()
        if len(bundle_id) != 64 or any(c not in "0123456789abcdef" for c in bundle_id):
            raise ValueError("The server bundle is invalid. Download HomeMon again.")
        stack = self.state / "stack" / bundle_id
        if not (stack / "version").is_file():
            stack.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                self.bundle,
                stack,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("version"),
            )
            store(stack / "version", bundle_id.encode())
        return self._docker(
            [
                "compose",
                "--project-name",
                "homemon-desktop",
                "--env-file",
                str(self.env_file),
                "-f",
                str(stack / "compose.yaml"),
                "-f",
                str(stack / "compose.quickstart.yaml"),
                "--profile",
                "tls",
                *args,
            ],
            timeout,
        )

    def start(self, address: str, notify: Callable[[str], None]) -> str:
        if address and not private_address(address):
            raise ValueError("Choose a private address on your network.")
        notify("Checking Docker...")
        self._check_engine()
        settings = self._settings()
        if not settings:
            import secrets

            settings = {
                name: secrets.token_hex(32)
                for name in (
                    "POSTGRES_PASSWORD",
                    "HOMEMON_ADMIN_TOKEN",
                    "HOMEMON_SETUP_KEY",
                    "GRAFANA_PASSWORD",
                )
            }
            settings["HOMEMON_API_PORT"] = str(available_port(8000))
            settings["HOMEMON_WEB_PORT"] = str(available_port(8170))
        settings.update(
            {
                "HOMEMON_IMAGE": self.image,
                "HOMEMON_LAN_IP": address or "127.0.0.1",
                "HOMEMON_TLS_HOST": address or "127.0.0.1",
                "HOMEMON_PAIR_URL": f"https://{address}:8443/pair" if address else "",
            }
        )
        self._save(settings)
        notify("Preparing the server. The first launch downloads Docker images...")
        self._compose("build", "api", timeout=900)
        if address:
            self._compose(
                "up",
                "-d",
                "--no-build",
                "--wait",
                "api",
                "ingress",
                "edge",
                timeout=180,
            )
            for _ in range(15):
                try:
                    checksum = self._compose(
                        "exec",
                        "-T",
                        "ingress",
                        "sha256sum",
                        "/data/caddy/pki/authorities/local/root.crt",
                    )
                except ValueError:
                    time.sleep(1)
                    continue
                settings["HOMEMON_PAIR_CA_SHA256"] = checksum.split()[0]
                break
            else:
                raise ValueError("HomeMon could not prepare the network certificate.")
        else:
            self._compose("stop", "edge", "ingress")
            settings["HOMEMON_PAIR_CA_SHA256"] = ""
        self._save(settings)
        self._compose("up", "-d", "--no-build", "--wait", "web", timeout=180)
        return self.dashboard_url()

    def _save(self, settings: dict[str, str]) -> None:
        store(
            self.env_file,
            "".join(f"{key}={value}\n" for key, value in settings.items()).encode(),
        )

    def dashboard_url(self) -> str:
        settings = self._settings()
        return f"http://127.0.0.1:{settings['HOMEMON_WEB_PORT']}/#setup={settings['HOMEMON_SETUP_KEY']}"

    def report(self, stop: Event, on_status: Callable[[str], None]) -> None:
        settings = self._settings()
        api = f"http://127.0.0.1:{settings['HOMEMON_API_PORT']}"
        path = self.state / "identity.json"
        with httpx.Client(
            base_url=api,
            trust_env=False,
            timeout=10,
            headers={"Authorization": f"Bearer {settings['HOMEMON_ADMIN_TOKEN']}"},
        ) as client:
            enroll(path, client, socket.gethostname()[:120])
        identity = json.loads(path.read_text())
        device_id = str(UUID(identity["id"]))
        run(
            api,
            device_id,
            identity["token"],
            self.state / "samples.db",
            10,
            1440,
            stop=stop,
            on_status=on_status,
        )

    def stop(self) -> None:
        if self.env_file.is_file():
            self._check_engine()
            self._compose("down", timeout=90)
