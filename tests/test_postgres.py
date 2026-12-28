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
