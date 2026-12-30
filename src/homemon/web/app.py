"""Loopback browser dashboard backed by read-only requests to HomeMon."""

import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from homemon.agent.runner import validate_url
from homemon.shared.schema import Enrollment

ASSETS = Path(__file__).with_name("static")
HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


@dataclass
class Pairing:
    name: str
    ticket: str
    expires: float
    seen: float
    approving: bool = False
    credentials: dict[str, Any] | None = None


def create_app(
    url: str,
    token: str,
    *,
    pairing: tuple[str, str, str] | None = None,
    firewall_rule: str = "",
) -> FastAPI:
    validate_url(url)
    if not token:
        raise ValueError("Set HOMEMON_ADMIN_TOKEN before opening the browser dashboard")
    pairings: dict[str, Pairing] = {}
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(ASSETS / "index.html", headers=HEADERS)

    @app.get("/assets/{name}")
    async def asset(name: str) -> FileResponse:
        if name not in {
            "dashboard.css",
            "dashboard.js",
            "setup.js",
            "pair.js",
            "discovery.js",
        }:
            raise HTTPException(404)
        return FileResponse(ASSETS / name, headers=HEADERS)

    def check_browser(request: Request) -> None:
        if (
            request.headers.get("x-homemon-dashboard") != "1"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
        ):
            raise HTTPException(403, "Open the dashboard directly on localhost")

    async def fetch(
        request: Request, path: str, enrollment: Enrollment | None = None
    ) -> JSONResponse:
        check_browser(request)
        try:
            async with httpx.AsyncClient(
                timeout=5, headers={"Authorization": f"Bearer {token}"}
            ) as client:
                target = url.rstrip("/") + path
                if enrollment is None:
                    response = await client.get(target)
                else:
                    response = await client.post(target, json=enrollment.model_dump())
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(
                502, "HomeMon API unavailable or access denied"
            ) from exc
        return JSONResponse(payload, status_code=response.status_code, headers=HEADERS)

    @app.get("/data/devices")
    async def devices(request: Request) -> JSONResponse:
        return await fetch(request, "/v1/devices")

    @app.get("/data/devices/{device_id}/history")
    async def history(request: Request, device_id: UUID) -> JSONResponse:
        return await fetch(request, f"/v1/devices/{device_id}/history?limit=120")

    def check_admin(request: Request, authorization: str) -> None:
        check_browser(request)
        if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Enter the home server administrator token")

    def prune_pairings() -> None:
        now = time.monotonic()
        for key in list(pairings):
            if pairings[key].expires < now and not pairings[key].approving:
                del pairings[key]

    @app.get("/pair")
    async def pair_page() -> FileResponse:
        return FileResponse(ASSETS / "pair.html", headers=HEADERS)

    @app.post("/pair/request")
    async def pair_request(request: Request, body: Enrollment) -> JSONResponse:
        check_browser(request)
        prune_pairings()
        if len(pairings) >= 100:
            raise HTTPException(429, "Too many open pairing requests")
        key = secrets.token_hex(12)
        ticket = secrets.token_urlsafe(32)
        now = time.monotonic()
        pairings[key] = Pairing(body.name, ticket, now + 300, now)
        return JSONResponse({"id": key, "ticket": ticket}, headers=HEADERS)

    @app.post("/pair/status/{key}")
    async def pair_status(
        request: Request, key: str, authorization: str = Header(default="")
    ) -> JSONResponse:
        check_browser(request)
        prune_pairings()
        entry = pairings.get(key)
        if entry is None or not hmac.compare_digest(
            authorization.encode(), f"Bearer {entry.ticket}".encode()
        ):
            raise HTTPException(404, "Pairing request expired")
        entry.seen = time.monotonic()
        if entry.credentials is None:
            return JSONResponse({"status": "waiting"}, headers=HEADERS)
        credentials = entry.credentials
        del pairings[key]
        return JSONResponse({"status": "approved", **credentials}, headers=HEADERS)

    @app.get("/data/pairing-link")
    async def pairing_link(request: Request) -> JSONResponse:
        check_browser(request)
        return JSONResponse(
            {
                "url": pairing[1] if pairing else os.getenv("HOMEMON_PAIR_URL", ""),
                "ca_sha256": pairing[2]
                if pairing
                else os.getenv("HOMEMON_PAIR_CA_SHA256", ""),
                **({"firewall_rule": firewall_rule} if firewall_rule else {}),
            },
            headers=HEADERS,
        )

    @app.get("/data/pairings")
    async def find_devices(request: Request) -> JSONResponse:
        check_browser(request)
        prune_pairings()
        now = time.monotonic()
        return JSONResponse(
            [
                {"id": key, "name": entry.name}
                for key, entry in pairings.items()
                if entry.credentials is None
                and not entry.approving
                and now - entry.seen < 20
            ],
            headers=HEADERS,
        )

    @app.post("/data/pairings/{key}/approve")
    async def approve(
        request: Request, key: str, authorization: str = Header(default="")
    ) -> JSONResponse:
        check_browser(request)
        setup_key = pairing[0] if pairing else os.getenv("HOMEMON_SETUP_KEY", "")
        if not setup_key or not hmac.compare_digest(
            request.headers.get("x-homemon-setup", "").encode(), setup_key.encode()
        ):
            check_admin(request, authorization)
        prune_pairings()
        entry = pairings.get(key)
        if entry is None or time.monotonic() - entry.seen >= 20:
            raise HTTPException(404, "Device is no longer waiting")
        if entry.approving or entry.credentials is not None:
            raise HTTPException(409, "Device already approved")
        entry.approving = True
        try:
            result = await fetch(request, "/v1/devices", Enrollment(name=entry.name))
            entry.credentials = json.loads(bytes(result.body))
            entry.expires = time.monotonic() + 300
        finally:
            entry.approving = False
        return JSONResponse({"status": "approved"}, headers=HEADERS)

    @app.post("/data/enrollment")
    async def enroll(
        request: Request, body: Enrollment, authorization: str = Header(default="")
    ) -> JSONResponse:
        check_admin(request, authorization)
        return await fetch(request, "/v1/devices", body)

    return app
