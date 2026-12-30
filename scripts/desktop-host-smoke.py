"""Start the same Compose stack and native reporter used by the desktop launcher."""

import hashlib
import ssl
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Timer
from urllib.parse import urldefrag

import httpx

from homemon.agent.desktop_host import DesktopHost, lan_addresses

with TemporaryDirectory(prefix="homemon-desktop-smoke-") as directory:
    host = DesktopHost(Path(directory), Path(sys.argv[1]))
    try:
        addresses = lan_addresses()
        dashboard, setup = urldefrag(
            host.start(addresses[0] if addresses else "", print)
        )
        assert setup.startswith("setup=")
        if addresses:
            link = (
                httpx.get(
                    dashboard + "data/pairing-link",
                    headers={"X-HomeMon-Dashboard": "1"},
                    timeout=10,
                )
                .raise_for_status()
                .json()
            )
            origin = link["url"].removesuffix("/pair")
            ca = httpx.get(
                origin + "/pair/ca", verify=False, trust_env=False, timeout=10
            )
            assert (
                hashlib.sha256(ca.raise_for_status().content).hexdigest()
                == link["ca_sha256"]
            )
            trust = ssl.create_default_context(cadata=ca.text)
            httpx.get(
                origin + "/health/ready", verify=trust, trust_env=False, timeout=10
            ).raise_for_status()
        stop = Event()

        def received(message: str) -> None:
            if message.startswith("Connected"):
                stop.set()
            else:
                raise RuntimeError(message)

        deadline = Timer(35, stop.set)
        deadline.start()
        try:
            host.report(stop, received)
        finally:
            deadline.cancel()
        response = httpx.get(
            dashboard + "data/devices", headers={"X-HomeMon-Dashboard": "1"}, timeout=10
        )
        devices = response.raise_for_status().json()
        assert len(devices) == 1 and devices[0]["latest"]
        print("Desktop host dashboard received native telemetry.")
    finally:
        host.stop()
