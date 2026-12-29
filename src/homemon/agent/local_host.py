"""Provision and run the server's built-in Linux reporter."""

import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

import httpx

from homemon.agent.runner import run

STATE = Path("/var/lib/homemon")
IDENTITY = STATE / "identity.json"


def enroll(path: Path, client: httpx.Client, name: str) -> None:
    state = json.loads(path.read_text()) if path.exists() else {}
    if state:
        existing = client.get("/v1/devices").raise_for_status().json()
        if any(d["id"] == state["id"] and not d["revoked"] for d in existing):
            return
    response = client.post("/v1/devices", json={"name": name}).raise_for_status()
    identity = response.json()
    UUID(identity["id"])
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as pending:
        json.dump({"id": identity["id"], "token": identity["token"]}, pending)
        staging = Path(pending.name)
    staging.replace(path)


def main() -> None:
    if sys.argv[1:] == ["enroll"]:
        token = os.environ["HOMEMON_ADMIN_TOKEN"]
        with httpx.Client(
            base_url="http://127.0.0.1:8000",
            headers={"Authorization": f"Bearer {token}"},
            timeout=10,
        ) as client:
            enroll(IDENTITY, client, os.environ.get("HOMEMON_HOST_NAME", "Home server"))
    elif sys.argv[1:] == ["report"]:
        identity = json.loads(IDENTITY.read_text())
        device_id = str(UUID(identity["id"]))
        heartbeat = STATE / "last-report"
        heartbeat.unlink(missing_ok=True)
        run(
            os.environ["HOMEMON_URL"],
            device_id,
            identity["token"],
            STATE / f"{device_id}.db",
            10,
            1440,
            heartbeat=heartbeat,
        )
    else:
        raise SystemExit("Expected enroll or report")


if __name__ == "__main__":
    main()
