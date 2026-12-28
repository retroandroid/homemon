"""Run on a disposable database only: this test downgrades the schema."""

import os
import subprocess

import pytest
from sqlalchemy import create_engine, text


@pytest.mark.integration
def test_migration_roundtrip_and_postgres_ingestion():
    url = os.getenv("HOMEMON_INTEGRATION_DATABASE_URL")
    if not url:
        pytest.skip(
            "Set HOMEMON_INTEGRATION_DATABASE_URL to a disposable PostgreSQL database"
        )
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
    with create_engine(url).connect() as connection:
        assert (
            connection.execute(text("SELECT count(*) FROM telemetry")).scalar_one() == 1
        )
