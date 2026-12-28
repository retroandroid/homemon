from datetime import UTC, datetime, timedelta

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from homemon.api import app as server
from homemon.api.db import Base, Device, Telemetry


def test_retention_and_offline_recovery(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'retention.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(server, "Session", sessions)
    now = datetime.now(UTC)
    with sessions() as session:
        session.add(
            Device(
                id="one",
                name="fixture",
                token_hash="unused",
                revoked=False,
                last_contact=now - timedelta(minutes=10),
                alert_rule={"stale_after_s": 120},
            )
        )
        session.flush()
        for name, captured in [
            ("expired", now - timedelta(days=server.settings.retention_days + 1)),
            ("current", now),
        ]:
            session.add(
                Telemetry(
                    device_id="one",
                    sample_id=name,
                    captured_at=captured,
                    received_at=now,
                    payload={},
                )
            )
        session.commit()
    assert server.maintenance_tick(set()) == {"one"}
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(Telemetry)) == 1
        device = session.get(Device, "one")
        device.last_contact = now
        session.commit()
    assert server.maintenance_tick({"one"}) == set()
    engine.dispose()
