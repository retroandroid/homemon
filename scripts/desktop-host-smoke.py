"""Exercise the desktop server, native hardware reporting and approved LAN devices."""

import hashlib
import ssl
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Timer
from urllib.parse import urldefrag

import httpx

from homemon.agent.collectors import LinuxCollector
from homemon.agent.desktop_host import lan_addresses
from homemon.agent.native_host import NativeHost

with TemporaryDirectory(prefix="homemon-desktop-smoke-") as directory:
    host = NativeHost(Path(directory), Path(sys.argv[1]))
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
            browser_headers = {"X-HomeMon-Dashboard": "1"}
            with httpx.Client(
                base_url=origin, verify=trust, trust_env=False, timeout=10
            ) as device:
                assert device.get("/data/devices").status_code == 404
                pending = (
                    device.post(
                        "/pair/request",
                        headers=browser_headers,
                        json={"name": "LAN probe"},
                    )
                    .raise_for_status()
                    .json()
                )
                httpx.post(
                    dashboard + f"data/pairings/{pending['id']}/approve",
                    headers={
                        **browser_headers,
                        "X-HomeMon-Setup": setup.removeprefix("setup="),
                    },
                    timeout=10,
                    trust_env=False,
                ).raise_for_status()
                identity = (
                    device.post(
                        f"/pair/status/{pending['id']}",
                        headers={
                            **browser_headers,
                            "Authorization": f"Bearer {pending['ticket']}",
                        },
                    )
                    .raise_for_status()
                    .json()
                )
                device.post(
                    f"/v1/devices/{identity['id']}/samples",
                    json=LinuxCollector().collect().model_dump(mode="json"),
                    headers={"Authorization": f"Bearer {identity['token']}"},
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
        assert len(devices) == (2 if addresses else 1)
        assert all(device["latest"] for device in devices)
        host.stop()
        restarted, _ = urldefrag(host.start(addresses[0] if addresses else "", print))
        restored = (
            httpx.get(
                restarted + "data/devices",
                headers={"X-HomeMon-Dashboard": "1"},
                timeout=10,
            )
            .raise_for_status()
            .json()
        )
        assert {device["id"] for device in restored} == {
            device["id"] for device in devices
        }
        if addresses:
            restored_link = (
                httpx.get(
                    restarted + "data/pairing-link",
                    headers={"X-HomeMon-Dashboard": "1"},
                    timeout=10,
                )
                .raise_for_status()
                .json()
            )
            assert restored_link == link
        print(
            "Desktop host dashboard received telemetry and retained it after restart."
        )
    finally:
        host.stop()
