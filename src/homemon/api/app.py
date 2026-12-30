import hashlib
import hmac
import json
import logging
import math
import secrets
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from sqlalchemy import delete, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as DBSession

from homemon.api.config import settings
from homemon.api.db import Device, Session, Telemetry
from homemon.shared.schema import AlertRule, Enrollment, Sample

REQUESTS = Counter(
    "homemon_requests_total", "API requests", ["method", "route", "status"]
)
LATENCY = Histogram("homemon_request_seconds", "API latency", ["route"])
INGEST = Counter("homemon_samples_total", "Samples", ["result"])
BUFFER = Gauge(
    "homemon_agent_buffer_ratio", "Last reported agent buffer pressure", ["device_id"]
)
DROPPED = Gauge(
    "homemon_agent_dropped_total_reported",
    "Last reported process-lifetime agent drops",
    ["device_id"],
)
DELAY = Histogram("homemon_reporting_delay_seconds", "Sample reporting delay")
DB_ERRORS = Counter("homemon_database_errors_total", "Database failures")
STALE = Gauge("homemon_stale_devices", "Offline enrolled devices")
OFFLINE = Counter("homemon_offline_events_total", "Device transitions to offline")
BUILD = Gauge("homemon_build_info", "Deployment version", ["version", "deployment"])
BUILD.labels(settings.version, settings.deployment).set(1)
log = logging.getLogger("homemon")


def reserve_report(device: Device, now: datetime) -> int:
    """Call under the device row lock. Return seconds to wait or zero on admission."""
    interval = timedelta(milliseconds=settings.report_interval_ms)
    # Each admission adds one interval of debt. Idle time pays it down.
    end = max(now, utc(device.report_until)) if device.report_until else now
    excess = end + interval - now - interval * settings.report_burst
    if excess > timedelta(0):
        return math.ceil(excess.total_seconds())
    device.report_until = end + interval
    return 0


def db(request: Request) -> Iterator[DBSession]:
    with Session() as session:
        if (
            request.method in {"POST", "PUT", "DELETE"}
            and session.get_bind().dialect.name == "sqlite"
        ):
            # SQLite ignores SELECT FOR UPDATE. Reserve its writer lock before
            # reading any device credentials or updating the reporting budget.
            session.execute(text("BEGIN IMMEDIATE"))
        yield session


DB = Annotated[DBSession, Depends(db)]


def admin(authorization: Annotated[str, Header()] = "") -> None:
    if not settings.admin_token or not hmac.compare_digest(
        authorization.encode(), f"Bearer {settings.admin_token}".encode()
    ):
        raise HTTPException(401, "Administrator credential required")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def maintenance_tick(previous: set[str]) -> set[str]:
    try:
        with Session() as session:
            now = datetime.now(UTC)
            expired = (
                select(Telemetry.id)
                .where(
                    Telemetry.captured_at
                    < now - timedelta(days=settings.retention_days)
                )
                .limit(10000)
            )
            session.execute(delete(Telemetry).where(Telemetry.id.in_(expired)))
            devices = session.scalars(
                select(Device).where(Device.revoked.is_(False))
            ).all()
            stale = {
                d.id
                for d in devices
                if d.last_contact is None
                or (now - utc(d.last_contact)).total_seconds()
                > d.alert_rule.get("stale_after_s", 120)
            }
            session.commit()
            STALE.set(len(stale))
            OFFLINE.inc(len(stale - previous))
            return stale
    except SQLAlchemyError:
        DB_ERRORS.inc()
        log.error('{"event":"maintenance_database_failure"}')
        return previous


async def maintenance() -> None:
    import asyncio

    previous: set[str] = set()
    while True:
        previous = await asyncio.to_thread(maintenance_tick, previous)
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    import asyncio

    if len(settings.admin_token) < 32 or settings.admin_token.startswith("REPLACE_"):
        raise RuntimeError("HOMEMON_ADMIN_TOKEN must contain at least 32 characters")
    if settings.retention_days < 1:
        raise RuntimeError("retention_days must be positive")
    task = asyncio.create_task(maintenance())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="HomeMon", version="0.1.0", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def validation_failure(request: Request, exc: RequestValidationError) -> Response:
    if request.url.path.endswith("/samples"):
        INGEST.labels("schema_rejected").inc()
    return Response(status_code=422, content="Invalid request data")


@app.middleware("http")
async def observe(request: Request, call_next: Any) -> Response:
    request_id = str(uuid4())
    if request.method in {"POST", "PUT"}:
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1048576:
                INGEST.labels("size_rejected").inc()
                return Response(status_code=413, content="Request exceeds 1 MiB")
        request._body = bytes(body)
    start = time.monotonic()
    status = 500
    try:
        response: Response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    except SQLAlchemyError:
        status = 503
        DB_ERRORS.inc()
        return Response(
            status_code=503,
            content="Database unavailable",
            headers={"X-Request-ID": request_id},
        )
    finally:
        route = getattr(request.scope.get("route"), "path", "unmatched")
        REQUESTS.labels(
            request.method
            if request.method
            in {"GET", "POST", "DELETE", "PUT", "HEAD", "OPTIONS", "PATCH"}
            else "OTHER",
            route,
            str(status),
        ).inc()
        LATENCY.labels(route).observe(time.monotonic() - start)
        log.info(
            json.dumps(
                {
                    "request_id": request_id,
                    "route": route,
                    "status": status,
                    "device_id": getattr(request.state, "device_id", None),
                }
            )
        )


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "alive"}


@app.get("/health/ready")
def ready(session: DB) -> dict[str, str]:
    session.execute(text("SELECT id FROM devices LIMIT 1"))
    return {"status": "ready"}


@app.get("/metrics")
def metrics(authorization: Annotated[str, Header()] = "") -> Response:
    expected = digest("homemon-metrics-v1:" + settings.admin_token)
    if not settings.admin_token or not hmac.compare_digest(
        authorization.encode(), f"Bearer {expected}".encode()
    ):
        raise HTTPException(401, "Metrics credential required")
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/devices", dependencies=[Depends(admin)], status_code=201)
def enroll(body: Enrollment, session: DB) -> dict[str, str]:
    token = secrets.token_urlsafe(32)
    device = Device(
        id=str(uuid4()),
        name=body.name,
        token_hash=digest(token),
        alert_rule=AlertRule().model_dump(),
    )
    session.add(device)
    session.commit()
    return {"id": device.id, "token": token}


def get_device(device_id: str, session: DBSession) -> Device:
    device = session.get(Device, device_id, with_for_update=True)
    if device is None:
        raise HTTPException(404, "Unknown device")
    return device


@app.post("/v1/devices/{device_id}/rotate", dependencies=[Depends(admin)])
def rotate(device_id: str, session: DB) -> dict[str, str]:
    device = get_device(device_id, session)
    if device.revoked:
        raise HTTPException(409, "Revoked devices must be re-enrolled")
    token = secrets.token_urlsafe(32)
    device.token_hash = digest(token)
    session.commit()
    return {"token": token}


@app.delete("/v1/devices/{device_id}", dependencies=[Depends(admin)])
def revoke(device_id: str, session: DB) -> dict[str, bool]:
    device = get_device(device_id, session)
    device.revoked = True
    session.commit()
    return {"revoked": True}


@app.put("/v1/devices/{device_id}/alert", dependencies=[Depends(admin)])
def configure_alert(device_id: str, rule: AlertRule, session: DB) -> dict[str, Any]:
    device = get_device(device_id, session)
    device.alert_rule = rule.model_dump()
    session.commit()
    return device.alert_rule


@app.post("/v1/devices/{device_id}/samples")
def ingest(
    device_id: str,
    sample: Sample,
    session: DB,
    request: Request,
    authorization: Annotated[str, Header()] = "",
) -> dict[str, str]:
    device = session.get(Device, device_id, with_for_update=True)
    if (
        device is None
        or not authorization.startswith("Bearer ")
        or device.revoked
        or not hmac.compare_digest(
            device.token_hash, digest(authorization.removeprefix("Bearer "))
        )
    ):
        INGEST.labels("unauthorized").inc()
        raise HTTPException(401, "Invalid device credential")
    request.state.device_id = device_id
    # PostgreSQL transaction timestamps can precede the row-lock wait.
    now = (
        session.execute(text("SELECT clock_timestamp()")).scalar_one()
        if session.get_bind().dialect.name == "postgresql"
        else datetime.now(UTC)
    )
    wait = reserve_report(device, now)
    if wait:
        INGEST.labels("rate_rejected").inc()
        raise HTTPException(
            429, "Reporting too frequently", headers={"Retry-After": str(wait)}
        )
    age = (now - sample.captured_at).total_seconds()
    if age < -60 or age > settings.retention_days * 86400:
        session.commit()
        INGEST.labels("timestamp_rejected").inc()
        raise HTTPException(422, "Timestamp outside permitted retention/future window")
    record = Telemetry(
        device_id=device_id,
        sample_id=str(sample.sample_id),
        captured_at=sample.captured_at,
        received_at=now,
        payload=sample.model_dump(mode="json"),
    )
    existing = session.scalar(
        select(Telemetry).where(
            Telemetry.device_id == device_id, Telemetry.sample_id == record.sample_id
        )
    )
    if existing is not None and existing.payload != record.payload:
        session.commit()
        raise HTTPException(409, "Sample ID reused with different content")
    device.last_contact = now
    if existing is None:
        session.add(record)
    session.commit()
    if existing is not None:
        INGEST.labels("duplicate").inc()
        return {"status": "duplicate"}
    INGEST.labels("accepted").inc()
    DELAY.observe(max(0, age))
    BUFFER.labels(device_id).set(
        sample.agent_status.buffer_depth / sample.agent_status.buffer_capacity
    )
    DROPPED.labels(device_id).set(sample.agent_status.dropped_total)
    return {"status": "accepted"}


@app.get("/v1/devices", dependencies=[Depends(admin)])
def devices(session: DB) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    result = []
    for device in session.scalars(select(Device).order_by(Device.name)):
        latest = session.scalar(
            select(Telemetry)
            .where(Telemetry.device_id == device.id)
            .order_by(Telemetry.captured_at.desc(), Telemetry.id.desc())
            .limit(1)
        )
        stale = device.last_contact is None or (
            now - utc(device.last_contact)
        ).total_seconds() > device.alert_rule.get("stale_after_s", 120)
        alerts = ["Device offline / stale"] if stale else []
        if latest:
            metric = device.alert_rule.get("metric", "cpu.utilization")
            value = latest.payload["readings"].get(metric, {}).get("value")
            if value is not None and value > device.alert_rule.get("threshold", 90):
                alerts.append(f"{metric} above threshold")
        result.append(
            {
                "id": device.id,
                "name": device.name,
                "revoked": device.revoked,
                "last_contact": device.last_contact,
                "stale": stale,
                "alerts": alerts,
                "alert_rule": device.alert_rule,
                "latest": latest.payload if latest else None,
            }
        )
    return result


@app.get("/v1/devices/{device_id}/history", dependencies=[Depends(admin)])
def history(device_id: str, session: DB, limit: int = 120) -> list[dict[str, Any]]:
    if session.get(Device, device_id) is None:
        raise HTTPException(404, "Unknown device")
    rows = session.scalars(
        select(Telemetry)
        .where(Telemetry.device_id == device_id)
        .order_by(Telemetry.captured_at.desc(), Telemetry.id.desc())
        .limit(max(1, min(limit, 1000)))
    ).all()
    return [row.payload for row in reversed(rows)]
