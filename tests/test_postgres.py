"""Run on a disposable database only: this test downgrades the schema."""

import os
import secrets
import subprocess

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool


@pytest.mark.integration
def test_migration_roundtrip_and_postgres_ingestion():
    url = os.getenv("HOMEMON_INTEGRATION_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set HOMEMON_INTEGRATION_DATABASE_URL to a disposable PostgreSQL database"
        )
    source = make_url(url)
    assert source.get_backend_name() == "postgresql"
    assert not (set(source.query) - {"host", "port", "sslmode", "sslrootcert"})
    name = "homemon_test_" + secrets.token_hex(10)
    engine = create_engine(source, isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        connection.exec_driver_sql(f"CREATE DATABASE {name}")
        try:
            run_roundtrip(
                source.set(database=name).render_as_string(hide_password=False)
            )
        finally:
            connection.exec_driver_sql(f"DROP DATABASE {name}")
    engine.dispose()


def run_roundtrip(url):
    env = {**os.environ, "HOMEMON_DATABASE_URL": url, "HOMEMON_ADMIN_TOKEN": "i" * 40}
    for revision in ["head", "base", "head"]:
        subprocess.run(
            ["alembic", "upgrade" if revision == "head" else "downgrade", revision],
            env=env,
            check=True,
        )
    subprocess.run(["alembic", "check"], env=env, check=True)
    # Separate process avoids the unit suite's SQLite engine and environment.
    subprocess.run(["python", "scripts/integration_smoke.py"], env=env, check=True)
    with create_engine(url, poolclass=NullPool).connect() as connection:
        assert (
            connection.execute(text("SELECT count(*) FROM telemetry")).scalar_one() == 1
        )
    exercise_workers(env)


def exercise_workers(env):
    import socket
    import time
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager

    import httpx

    from homemon.shared.schema import Sample

    @contextmanager
    def worker():
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            fd = listener.fileno()
            process = subprocess.Popen(
                ["uvicorn", "homemon.api.app:app", "--fd", str(fd), "--no-access-log"],
                env={
                    **env,
                    "HOMEMON_REPORT_BURST": "2",
                    "HOMEMON_REPORT_INTERVAL_MS": "60000",
                },
                pass_fds=(fd,),
            )
            try:
                with httpx.Client(
                    base_url=f"http://127.0.0.1:{port}", timeout=5, trust_env=False
                ) as client:
                    for _ in range(150):
                        if process.poll() is not None:
                            pytest.fail("API exited during startup")
                        try:
                            if client.get("/health/ready").is_success:
                                break
                        except httpx.ConnectError:
                            pass
                        time.sleep(0.1)
                    else:
                        pytest.fail("API did not start")
                    yield client
            finally:
                process.terminate()
                process.wait(timeout=20)

    def enroll(client):
        return (
            client.post(
                "/v1/devices",
                json={"name": "Worker test"},
                headers={"Authorization": "Bearer " + env["HOMEMON_ADMIN_TOKEN"]},
            )
            .raise_for_status()
            .json()
        )

    def send(client, device):
        return client.post(
            f"/v1/devices/{device['id']}/samples",
            json=Sample(
                boot_id="worker", uptime_s=1, specs={}, readings={}, interfaces=[]
            ).model_dump(mode="json"),
            headers={"Authorization": "Bearer " + device["token"]},
        )

    with worker() as first, worker() as second:
        device = enroll(first)
        assert send(second, {**device, "token": "invalid"}).status_code == 401
        assert send(first, device).status_code == 200
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda c: send(c, device), [first, second]))
        assert sorted(r.status_code for r in responses) == [200, 429]
        for client in [first, second]:
            rejected = send(client, device)
            assert rejected.status_code == 429
            assert 1 <= int(rejected.headers["Retry-After"]) <= 60
        assert send(second, enroll(first)).status_code == 200
    with worker() as restarted:
        assert send(restarted, device).status_code == 429
