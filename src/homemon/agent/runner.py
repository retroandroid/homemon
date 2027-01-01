import json
import logging
import platform
import random
import signal
import sqlite3
import ssl
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

import httpx

from homemon.agent.collectors import Collector, LinuxCollector
from homemon.agent.windows import WindowsCollector
from homemon.agent.workloads import WorkloadSettings, collect_workloads
from homemon.shared.schema import Sample

log = logging.getLogger("homemon.agent")


class Buffer:
    """Durable, bounded FIFO; oldest samples are evicted explicitly under pressure."""

    def __init__(self, path: Path, capacity: int = 1440) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self.connection = sqlite3.connect(path)
        path.chmod(0o600)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS queue (seq INTEGER PRIMARY KEY, body TEXT NOT NULL)"
        )
        self.connection.commit()

    def add(self, sample: Sample) -> int:
        with self.connection:
            self.connection.execute(
                "INSERT INTO queue(body) VALUES (?)", (sample.model_dump_json(),)
            )
            count = self.connection.execute("SELECT COUNT(*) FROM queue").fetchone()[0]
            dropped = max(0, count - self.capacity)
            self.connection.execute(
                "DELETE FROM queue WHERE seq IN (SELECT seq FROM queue ORDER BY seq LIMIT ?)",
                (dropped,),
            )
        return int(dropped)

    def pending(self) -> list[tuple[int, str]]:
        return self.connection.execute(
            "SELECT seq, body FROM queue ORDER BY seq LIMIT 100"
        ).fetchall()

    def ack(self, seq: int) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM queue WHERE seq = ?", (seq,))

    def depth(self) -> int:
        return int(self.connection.execute("SELECT COUNT(*) FROM queue").fetchone()[0])

    def close(self) -> None:
        self.connection.close()


def validate_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ValueError(
            "HTTPS is required except on loopback; certificate verification cannot be disabled"
        )


def run(
    url: str,
    device_id: str,
    token: str,
    state: Path,
    interval: float,
    capacity: int,
    *,
    heartbeat: Path | None = None,
    stop: threading.Event | None = None,
    on_status: Callable[[str], None] | None = None,
    transport_security: ssl.SSLContext | bool = True,
    workloads: WorkloadSettings | None = None,
) -> None:
    validate_url(url)
    if interval < 1:
        raise ValueError("interval must be >= 1 second")
    if stop is None:
        stop = threading.Event()
        stop_event = stop
        for signum in (signal.SIGINT, signal.SIGTERM):
            signal.signal(signum, lambda *_: stop_event.set())
    state.parent.mkdir(parents=True, exist_ok=True)
    collector: Collector = (
        WindowsCollector() if platform.system() == "Windows" else LinuxCollector()
    )
    workload_error = None
    if workloads is None:
        try:
            workloads = WorkloadSettings.from_environment()
        except ValueError as exc:
            workload_error = str(exc)
            workloads = WorkloadSettings()
    buffer = Buffer(state, capacity)
    failures = 0
    dropped_total = 0
    retry_at = 0.0
    import time

    try:
        with httpx.Client(
            timeout=10,
            verify=transport_security,
            trust_env=transport_security is True,
            headers={"Authorization": f"Bearer {token}"},
        ) as client:
            while not stop.is_set():
                sample = collector.collect()
                collect_workloads(sample, workloads)
                if workload_error is not None:
                    sample.specs["monitor.settings"] = workload_error
                sample.agent_status.buffer_depth = min(capacity, buffer.depth() + 1)
                sample.agent_status.buffer_capacity = capacity
                sample.agent_status.dropped_total = dropped_total
                dropped = buffer.add(sample)
                dropped_total += dropped
                if time.monotonic() >= retry_at:
                    for seq, body in buffer.pending():
                        if stop.is_set():
                            break
                        try:
                            response = client.post(
                                f"{url}/v1/devices/{device_id}/samples",
                                json=json.loads(body),
                            )
                            if response.status_code in {409, 413, 422}:
                                log.error(
                                    json.dumps(
                                        {
                                            "event": "sample_discarded",
                                            "status": response.status_code,
                                        }
                                    )
                                )
                                buffer.ack(seq)
                                continue
                            if response.status_code == 429:
                                if on_status:
                                    on_status("Server busy · readings queued")
                                try:
                                    wait = int(response.headers.get("Retry-After", "1"))
                                except ValueError:
                                    wait = 1
                                retry_at = (
                                    time.monotonic()
                                    + max(1, min(wait, 600))
                                    + random.uniform(0, 0.25)
                                )
                                log.warning(
                                    json.dumps(
                                        {
                                            "event": "rate_limited",
                                            "device_id": device_id,
                                        }
                                    )
                                )
                                break
                            response.raise_for_status()
                            buffer.ack(seq)
                            if heartbeat is not None:
                                heartbeat.touch()
                            failures = 0
                            if on_status:
                                on_status("Connected · sending readings")
                        except httpx.HTTPError as exc:
                            if on_status:
                                reason = (
                                    f"HTTP {exc.response.status_code}"
                                    if isinstance(exc, httpx.HTTPStatusError)
                                    else type(exc).__name__
                                )
                                on_status(f"Retrying · {reason}")
                            failures = min(failures + 1, 10)
                            retry_at = time.monotonic() + random.uniform(
                                0, min(300, 2**failures)
                            )
                            log.warning(
                                json.dumps(
                                    {
                                        "event": "report_failed",
                                        "device_id": device_id,
                                        "retry_count": failures,
                                        "error": type(exc).__name__,
                                        "http_status": exc.response.status_code
                                        if isinstance(exc, httpx.HTTPStatusError)
                                        else None,
                                    }
                                )
                            )
                            break
                log.info(
                    json.dumps(
                        {
                            "event": "buffer_pressure",
                            "device_id": device_id,
                            "queue_depth": buffer.depth(),
                            "dropped": dropped,
                            "capacity": capacity,
                        }
                    )
                )
                stop.wait(interval)
    finally:
        buffer.close()
