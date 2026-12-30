"""Enroll a sender and keep its device credentials on that machine."""

import hashlib
import hmac
import json
import os
import re
import socket
import ssl
import sys
import time
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from homemon.agent.runner import run

STATE = Path(".secrets")
IDENTITY = STATE / "joined.json"
CA = STATE / "pair-ca.pem"


def store(path: Path, content: bytes) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        pending.write(content)
        temporary = Path(pending.name)
    temporary.replace(path)


def bootstrap(
    url: str,
    checksum: str,
    *,
    identity_path: Path | None = None,
    ca_path: Path | None = None,
    status: Callable[[str], None] | None = None,
    stop: Event | None = None,
) -> None:
    notify = status or (lambda message: print(message, flush=True))
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or not re.fullmatch(r"[a-fA-F0-9]{64}", checksum)
    ):
        raise ValueError("Copy the connection code from Find devices")
    url = url.rstrip("/")
    # Only fetch a public certificate, then authenticate it against the
    # checksum supplied out of band in the operator's connection code.
    response = httpx.get(url + "/pair/ca", verify=False, trust_env=False, timeout=8)
    response.raise_for_status()
    pem = response.content
    if len(pem) > 8192 or not hmac.compare_digest(
        hashlib.sha256(pem).hexdigest(), checksum.lower()
    ):
        raise ValueError(
            "The server certificate changed. Copy a fresh connection code."
        )
    context = ssl.create_default_context(cadata=pem.decode("ascii"))
    headers = {"X-HomeMon-Dashboard": "1"}
    with httpx.Client(
        base_url=url, verify=context, trust_env=False, timeout=10
    ) as client:
        pending = (
            client.post(
                "/pair/request",
                headers=headers,
                json={"name": socket.gethostname()[:120]},
            )
            .raise_for_status()
            .json()
        )
        key = pending["id"]
        if not re.fullmatch(r"[a-f0-9]{24}", key):
            raise ValueError("Unexpected pairing response")
        notify(f"On the host, open Find devices and approve code {key[-6:].upper()}.")
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            if stop is not None:
                if stop.wait(2.5):
                    raise ValueError("Pairing canceled")
            else:
                time.sleep(2.5)
            result = (
                client.post(
                    f"/pair/status/{key}",
                    headers={**headers, "Authorization": f"Bearer {pending['ticket']}"},
                )
                .raise_for_status()
                .json()
            )
            if result["status"] == "approved":
                identity = {
                    "url": url,
                    "id": str(UUID(result["id"])),
                    "token": result["token"],
                }
                store(ca_path or CA, pem)
                store(identity_path or IDENTITY, json.dumps(identity).encode())
                notify("Approved · sending first sample")
                return
    raise ValueError("Approval timed out. Try connecting again.")


def main() -> None:
    os.umask(0o077)
    args = sys.argv[1:]
    try:
        if IDENTITY.exists():
            state = json.loads(IDENTITY.read_text())
            if args and (len(args) != 2 or args[0].rstrip("/") != state["url"]):
                raise ValueError("This checkout is already connected to another server")
        elif len(args) == 2:
            bootstrap(*args)
            state = json.loads(IDENTITY.read_text())
        else:
            raise ValueError("Copy the join command from Find devices on your server")
        os.environ["SSL_CERT_FILE"] = str(CA.resolve())
        device = str(UUID(state["id"]))
        run(
            state["url"], device, state["token"], STATE / f"agent-{device}.db", 10, 1440
        )
    except httpx.HTTPStatusError as exc:
        raise SystemExit(
            f"Server returned HTTP {exc.response.status_code} during pairing"
        ) from None
    except httpx.RequestError as exc:
        raise SystemExit(f"Cannot connect to HomeMon ({type(exc).__name__})") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
