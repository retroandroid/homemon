"""Loopback browser dashboard backed by read-only requests to HomeMon."""

import hmac
from pathlib import Path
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


def create_app(url: str, token: str) -> FastAPI:
    validate_url(url)
    if not token:
        raise ValueError("Set HOMEMON_ADMIN_TOKEN before opening the browser dashboard")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(ASSETS / "index.html", headers=HEADERS)

    @app.get("/assets/{name}")
    async def asset(name: str) -> FileResponse:
        if name not in {"dashboard.css", "dashboard.js", "setup.js"}:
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

    @app.post("/data/enrollment")
    async def enroll(
        request: Request, body: Enrollment, authorization: str = Header(default="")
    ) -> JSONResponse:
        check_browser(request)
        if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Enter the home server administrator token")
        return await fetch(request, "/v1/devices", body)

    return app
