"""Local real collection -> loopback API -> disposable PG -> headless live TUI.

Explicit command; never scans or contacts remote devices. Requires a disposable
HOMEMON_INTEGRATION_DATABASE_URL and creates one test enrollment/sample.
"""

import asyncio
import os
import secrets
import socket
import subprocess
import time

import httpx
from textual.widgets import DataTable, Static

from homemon.agent.collectors import LinuxCollector
from homemon.tui.app import Dashboard


def main() -> None:
    url = os.environ["HOMEMON_INTEGRATION_DATABASE_URL"]
    token = secrets.token_urlsafe(32)
    env = {**os.environ, "HOMEMON_DATABASE_URL": url, "HOMEMON_ADMIN_TOKEN": token}
    subprocess.run(["alembic", "upgrade", "head"], env=env, check=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    api = subprocess.Popen(
        [
            "uvicorn",
            "homemon.api.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
        ],
        env=env,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(
            base_url=base, timeout=5, headers={"Authorization": "Bearer " + token}
        ) as client:
            for _ in range(50):
                try:
                    if client.get("/health/ready").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError("API failed to become ready")
            response = client.post(
                "/v1/devices", json={"name": "Local actual Linux validation"}
            )
            response.raise_for_status()
            device = response.json()
            sample = LinuxCollector().collect()
            response = client.post(
                f"/v1/devices/{device['id']}/samples",
                json=sample.model_dump(mode="json"),
                headers={"Authorization": "Bearer " + device["token"]},
            )
            response.raise_for_status()

            async def verify() -> None:
                app = Dashboard(base, token)
                async with app.run_test(size=(150, 48)) as pilot:
                    await pilot.pause(0.5)
                    await app.workers.wait_for_complete()
                    assert app.query_one(DataTable).row_count >= 1
                    await app.show_detail(device["id"])
                    assert "Local actual Linux validation" in str(
                        app.query_one("#info", Static).content
                    )

            asyncio.run(verify())
            client.delete(f"/v1/devices/{device['id']}").raise_for_status()
        print("PASS: actual local Linux -> HTTP API -> PostgreSQL -> live Textual")
    finally:
        api.terminate()
        api.wait(timeout=20)


if __name__ == "__main__":
    main()
