"""Desktop server running on unprivileged ports with a per-user SQLite database."""

import asyncio
import hashlib
import json
import os
import platform
import re
import secrets
import shlex
import socket
import sqlite3
from collections.abc import Callable
from ipaddress import IPv4Network
from pathlib import Path
from threading import Event, Thread
from typing import Any
from uuid import UUID

import httpx
import psutil
import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine, event
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from homemon.agent.desktop_host import PRIVATE_RANGES, private_address
from homemon.agent.desktop_tls import desktop_certificate
from homemon.agent.local_host import enroll
from homemon.agent.pairing import store
from homemon.agent.runner import run

_SAMPLE = re.compile(r"/v1/devices/[0-9a-f-]{36}/samples\Z")
_PAIR_STATUS = re.compile(r"/pair/status/[0-9a-f]{24}\Z")
_PAIR_GET = {"/pair", "/assets/pair.js", "/assets/dashboard.css"}


def route_requests(api: ASGIApp, web: ASGIApp, ca: bytes | None = None) -> ASGIApp:
    async def dispatch(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await api(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        if ca is None:
            app = api if path.startswith(("/v1/", "/health/")) else web
        elif (method, path) == ("GET", "/pair/ca"):
            await Response(ca, media_type="application/x-pem-file")(
                scope, receive, send
            )
            return
        elif (method, path) == ("GET", "/health/ready") or (
            method == "POST" and _SAMPLE.fullmatch(path)
        ):
            app = api
        elif (method == "GET" and path in _PAIR_GET) or (
            method == "POST"
            and (path == "/pair/request" or _PAIR_STATUS.fullmatch(path))
        ):
            # The public pairing routes share the private dashboard's approval store.
            scope = dict(scope)
            scope["headers"] = [
                (key, value) for key, value in scope["headers"] if key != b"host"
            ] + [(b"host", b"localhost")]
            app = web
        else:
            await Response(status_code=404)(scope, receive, send)
            return
        if ca is not None and method == "POST":
            size = 0
            body = bytearray()
            try:
                async with asyncio.timeout(10):
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        size += len(chunk)
                        if size > 1_048_576:
                            await Response(status_code=413)(scope, receive, send)
                            return
                        body.extend(chunk)
                        if not message.get("more_body"):
                            break
            except TimeoutError:
                await Response(status_code=408)(scope, receive, send)
                return

            buffered: bytes | None = bytes(body)

            async def replay() -> Message:
                nonlocal buffered
                if buffered is None:
                    return await receive()
                data, buffered = buffered, None
                return {"type": "http.request", "body": data}

            await app(scope, replay, send)
        else:
            await app(scope, receive, send)

    return dispatch


def listen(address: str, port: int) -> socket.socket:
    listener = socket.socket()
    if os.name != "nt":
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((address, port))
    except OSError:
        listener.close()
        raise
    return listener


def ufw_lan_rule(address: str, port: int) -> str:
    """Suggest a rule only for the private subnet on the listening interface."""
    if platform.system() != "Linux" or not address:
        return ""
    try:
        configuration = Path("/etc/ufw/ufw.conf").read_text()
    except OSError:
        return ""
    if not re.search(r"^ENABLED\s*=\s*yes\s*$", configuration, re.MULTILINE):
        return ""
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
            except ValueError:
                return ""
            if any(network.subnet_of(private) for private in PRIVATE_RANGES):
                return (
                    f"sudo ufw allow in on {shlex.quote(interface)} from {network} "
                    f"to {address} port {port} proto tcp"
                )
    return ""


class NativeHost:
    def __init__(self, state: Path, migrations: Path) -> None:
        self.state = state
        self.migrations = migrations
        self.env = {
            key: value for key, value in os.environ.items() if key != "LD_LIBRARY_PATH"
        }
        self._thread: Thread | None = None
        self._servers: list[uvicorn.Server] = []
        self._error: str | None = None
        self._url = ""
        self._token = ""

    def start(self, address: str, notify: Callable[[str], None]) -> str:
        if self._thread and self._thread.is_alive():
            return self.dashboard_url()
        if address and not private_address(address):
            raise ValueError("Choose a private address on your network.")
        notify("Starting HomeMon...")
        ready = Event()
        self._error = None
        self._thread = Thread(target=self._serve, args=(address, ready), daemon=True)
        self._thread.start()
        if not ready.wait(20):
            self.stop()
            raise ValueError("HomeMon did not start in time.")
        if self._error:
            self.stop()
            raise ValueError(self._error)
        return self.dashboard_url()

    def _serve(self, address: str, ready: Event) -> None:
        listeners: list[socket.socket] = []
        lock: sqlite3.Connection | None = None
        try:
            self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
            lock = sqlite3.connect(self.state / "host-lock.db", timeout=0)
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                raise ValueError(
                    "HomeMon is already hosting from another window."
                ) from exc
            path = self.state / "host.json"
            state = (
                json.loads(path.read_text())
                if path.exists()
                else {
                    "token": secrets.token_hex(32),
                    "setup": secrets.token_hex(32),
                }
            )
            self._token, setup = state["token"], state["setup"]

            from homemon.api.app import app as api
            from homemon.api.config import settings
            from homemon.api.db import Session
            from homemon.web.app import create_app

            database = URL.create("sqlite", database=str(self.state / "telemetry.db"))
            engine = create_engine(database)
            try:

                @event.listens_for(engine, "connect")
                def tune(connection: Any, _: Any) -> None:
                    connection.execute("PRAGMA foreign_keys = ON")
                    connection.execute("PRAGMA busy_timeout = 5000")

                with engine.connect() as connection:
                    connection.exec_driver_sql("PRAGMA journal_mode=WAL")
                    connection.commit()
                    configuration = Config()
                    configuration.set_main_option(
                        "script_location", str(self.migrations).replace("%", "%%")
                    )
                    configuration.attributes["connection"] = connection
                    command.upgrade(configuration, "head")

                settings.admin_token = self._token
                Session.configure(bind=engine)
                listeners.append(listen("127.0.0.1", 0))
                self._url = f"http://127.0.0.1:{listeners[0].getsockname()[1]}"
                ca, certificate, key = (
                    desktop_certificate(self.state, address)
                    if address
                    else (None, None, None)
                )
                if address:
                    try:
                        listener = listen(address, int(state.get("lan_port", 8443)))
                    except OSError as exc:
                        if "lan_port" in state:
                            raise ValueError(
                                f"Cannot open {address}:{state['lan_port']}. Check that the address is still assigned "
                                "and no other app is using HomeMon's port."
                            ) from exc
                        try:
                            listener = listen(address, 0)
                        except OSError as exc:
                            raise ValueError(
                                f"Cannot listen on {address}. Check that it is still assigned to this computer."
                            ) from exc
                    listeners.append(listener)
                    state["lan_port"] = listener.getsockname()[1]
                store(path, json.dumps(state).encode())
                web = create_app(
                    self._url,
                    self._token,
                    pairing=(
                        setup,
                        f"https://{address}:{state['lan_port']}/pair" if ca else "",
                        hashlib.sha256(ca).hexdigest() if ca else "",
                    ),
                    firewall_rule=ufw_lan_rule(address, int(state["lan_port"]))
                    if ca
                    else "",
                )
                self._servers = [
                    self._server(
                        TrustedHostMiddleware(
                            route_requests(api, web),
                            allowed_hosts=["127.0.0.1", "localhost"],
                        )
                    )
                ]
                if ca and certificate and key:
                    self._servers.append(
                        self._server(
                            route_requests(api, web, ca),
                            lifespan="off",
                            ssl_certfile=str(certificate),
                            ssl_keyfile=str(key),
                            limit_concurrency=24,
                            backlog=32,
                        )
                    )

                async def serve() -> None:
                    tasks = [
                        asyncio.create_task(server.serve(sockets=[listener]))
                        for server, listener in zip(
                            self._servers, listeners, strict=True
                        )
                    ]
                    try:
                        while not all(server.started for server in self._servers):
                            if any(task.done() for task in tasks):
                                raise ValueError(
                                    "HomeMon's HTTP server could not start."
                                )
                            await asyncio.sleep(0.025)
                        ready.set()
                        await asyncio.gather(*tasks)
                    finally:
                        for server in self._servers:
                            server.should_exit = True
                        await asyncio.gather(*tasks, return_exceptions=True)

                self._url += f"/#setup={setup}"
                asyncio.run(serve())
            finally:
                engine.dispose()
        except (Exception, SystemExit) as exc:
            self._error = (
                str(exc)
                if isinstance(exc, ValueError)
                else "HomeMon could not start its local server."
            )
            store(
                self.state / "server-error.log",
                str(exc).encode("utf-8", errors="replace"),
            )
        finally:
            for listener in listeners:
                listener.close()
            if lock:
                lock.close()
            ready.set()

    @staticmethod
    def _server(app: ASGIApp, **kwargs: Any) -> uvicorn.Server:
        return uvicorn.Server(
            uvicorn.Config(
                app,
                loop="asyncio",
                http="h11",
                ws="none",
                access_log=False,
                proxy_headers=False,
                timeout_keep_alive=3,
                timeout_graceful_shutdown=3,
                h11_max_incomplete_event_size=16_384,
                log_config=None,
                **kwargs,
            )
        )

    def dashboard_url(self) -> str:
        if not self._url:
            raise ValueError("Start HomeMon before opening the dashboard.")
        return self._url

    def report(self, stop: Event, on_status: Callable[[str], None]) -> None:
        base = self.dashboard_url().split("/#", 1)[0]
        path = self.state / "identity.json"
        with httpx.Client(
            base_url=base,
            timeout=10,
            trust_env=False,
            headers={"Authorization": f"Bearer {self._token}"},
        ) as client:
            enroll(path, client, socket.gethostname()[:120])
        identity = json.loads(path.read_text())
        run(
            base,
            str(UUID(identity["id"])),
            identity["token"],
            self.state / "samples.db",
            10,
            1440,
            stop=stop,
            on_status=on_status,
        )

    def stop(self) -> None:
        for server in self._servers:
            server.should_exit = True
        if self._thread:
            self._thread.join(timeout=8)
        self._url = ""
