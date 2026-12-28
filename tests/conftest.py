import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("HOMEMON_ADMIN_TOKEN", "a" * 40)
os.environ.setdefault("HOMEMON_DATABASE_URL", "sqlite:////tmp/homemon-tests-default.db")

from homemon.api.app import app, db  # noqa: E402
from homemon.api.db import Base  # noqa: E402


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'test.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)

    def override():
        with sessions() as session:
            yield session

    app.dependency_overrides[db] = override
    # Lifespan maintenance is tested against PostgreSQL separately.
    with TestClient(app, raise_server_exceptions=True) as result:
        yield result
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def admin() -> dict[str, str]:
    return {"Authorization": "Bearer " + os.environ["HOMEMON_ADMIN_TOKEN"]}
