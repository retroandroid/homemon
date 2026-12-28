import os
import tempfile
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ["HOMEMON_ADMIN_TOKEN"] = "a" * 40
_sandbox = tempfile.TemporaryDirectory()
os.environ["HOMEMON_DATABASE_URL"] = f"sqlite:///{_sandbox.name}/tests.db"

from homemon.api.app import app, db  # noqa: E402
from homemon.api.db import Base  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch) -> Iterator[TestClient]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)

    def override():
        with sessions() as session:
            yield session

    monkeypatch.setattr("homemon.api.app.Session", sessions)
    app.dependency_overrides[db] = override
    # Lifespan maintenance is tested against PostgreSQL separately.
    with TestClient(app, raise_server_exceptions=True) as result:
        yield result
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def admin() -> dict[str, str]:
    return {"Authorization": "Bearer " + os.environ["HOMEMON_ADMIN_TOKEN"]}
