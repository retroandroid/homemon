from datetime import UTC, datetime, timedelta

from homemon.shared.schema import Reading, Sample


def payload():
    return Sample(
        boot_id="fixture-boot",
        uptime_s=10,
        specs={"cpu": "fixture"},
        readings={"cpu.utilization": Reading(value=95, unit="%", source="fixture")},
        interfaces=[],
    ).model_dump(mode="json")


def enroll(client, admin):
    response = client.post("/v1/devices", json={"name": "Workstation"}, headers=admin)
    assert response.status_code == 201
    return response.json()


def test_enrollment_rotation_revocation_and_history(client, admin):
    assert client.post("/v1/devices", json={"name": "unauthorized"}).status_code == 401
    device = enroll(client, admin)
    headers = {"Authorization": f"Bearer {device['token']}"}
    path = f"/v1/devices/{device['id']}/samples"
    sample = payload()
    assert client.post(path, json=sample, headers=headers).json() == {
        "status": "accepted"
    }
    first_contact = client.get("/v1/devices", headers=admin).json()[0]["last_contact"]
    assert client.post(path, json=sample, headers=headers).json() == {
        "status": "duplicate"
    }
    assert (
        client.get("/v1/devices", headers=admin).json()[0]["last_contact"]
        > first_contact
    )
    changed = {**sample, "uptime_s": 11}
    assert client.post(path, json=changed, headers=headers).status_code == 409
    assert (
        len(client.get(f"/v1/devices/{device['id']}/history", headers=admin).json())
        == 1
    )
    listed = client.get("/v1/devices", headers=admin).json()[0]
    assert not listed["stale"]
    assert listed["alerts"] == ["cpu.utilization above threshold"]
    assert "token_hash" not in listed
    rotated = client.post(f"/v1/devices/{device['id']}/rotate", headers=admin).json()
    assert client.post(path, json=payload(), headers=headers).status_code == 401
    headers = {"Authorization": f"Bearer {rotated['token']}"}
    assert client.post(path, json=payload(), headers=headers).status_code == 200
    assert (
        client.delete(f"/v1/devices/{device['id']}", headers=admin).status_code == 200
    )
    assert client.post(path, json=payload(), headers=headers).status_code == 401
    assert (
        client.post(f"/v1/devices/{device['id']}/rotate", headers=admin).status_code
        == 409
    )


def test_timestamps_and_rule_validation(client, admin):
    device = enroll(client, admin)
    sample = payload()
    path = f"/v1/devices/{device['id']}/samples"
    headers = {"Authorization": f"Bearer {device['token']}"}
    for offset in [timedelta(days=31), -timedelta(minutes=5)]:
        sample["captured_at"] = (datetime.now(UTC) - offset).isoformat()
        assert client.post(path, json=sample, headers=headers).status_code == 422
    sample["captured_at"] = "2026-01-01T12:00:00"
    assert client.post(path, json=sample, headers=headers).status_code == 422
    assert (
        client.put(
            f"/v1/devices/{device['id']}/alert",
            json={"stale_after_s": 1},
            headers=admin,
        ).status_code
        == 422
    )
    assert client.get("/metrics").status_code == 401
    assert client.get("/health/ready").status_code == 200


def test_out_of_order_latest_is_capture_order(client, admin):
    device = enroll(client, admin)
    newer, older = payload(), payload()
    older["captured_at"] = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    for sample in [newer, older]:
        assert (
            client.post(
                f"/v1/devices/{device['id']}/samples",
                json=sample,
                headers={"Authorization": f"Bearer {device['token']}"},
            ).status_code
            == 200
        )
    latest = client.get("/v1/devices", headers=admin).json()[0]["latest"]
    assert latest["sample_id"] == newer["sample_id"]


def test_credentials_are_device_scoped_and_body_is_bounded(client, admin):
    first, second = enroll(client, admin), enroll(client, admin)
    path = f"/v1/devices/{second['id']}/samples"
    assert (
        client.post(
            path, json=payload(), headers={"Authorization": f"Bearer {first['token']}"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            path,
            content=b"x" * (1048576 + 1),
            headers={"Authorization": f"Bearer {second['token']}"},
        ).status_code
        == 413
    )
    sample = payload()
    sample["schema_version"] = 2
    assert (
        client.post(
            path, json=sample, headers={"Authorization": f"Bearer {second['token']}"}
        ).status_code
        == 422
    )


def test_stale_device_can_configure_threshold(client, admin):
    device = enroll(client, admin)
    assert client.get("/v1/devices", headers=admin).json()[0]["stale"]
    rule = {"metric": "cpu.utilization", "threshold": 99, "stale_after_s": 300}
    assert (
        client.put(f"/v1/devices/{device['id']}/alert", headers=admin, json=rule).json()
        == rule
    )
    assert (
        client.post(
            f"/v1/devices/{device['id']}/samples",
            json=payload(),
            headers={"Authorization": f"Bearer {device['token']}"},
        ).status_code
        == 200
    )
    assert client.get("/v1/devices", headers=admin).json()[0]["alerts"] == []


def test_metrics_scope_and_validation_privacy(client, admin):
    from homemon.api.app import digest, settings

    scoped = {
        "Authorization": "Bearer "
        + digest("homemon-metrics-v1:" + settings.admin_token)
    }
    assert client.get("/metrics", headers=scoped).status_code == 200
    assert client.get("/metrics", headers=admin).status_code == 401
    assert client.get("/v1/devices", headers=scoped).status_code == 401
    result = client.post("/v1/devices", headers=admin, json={"name": "private"})
    assert result.headers["cache-control"] == "no-store"
    invalid = client.post(
        "/v1/devices", headers=admin, json={"name": "private", "extra": "secret-marker"}
    )
    assert invalid.status_code == 422 and "secret-marker" not in invalid.text
    assert client.post("/v1/devices/unknown/samples", json=payload()).status_code == 401


def test_reporting_budget(client, admin):
    from homemon.api.app import allow_sample

    device = enroll(client, admin)
    key = device["id"]
    import time

    now = time.monotonic()
    assert all(allow_sample(key, now) for _ in range(120))
    assert allow_sample("other", now)
    response = client.post(
        f"/v1/devices/{key}/samples",
        json=payload(),
        headers={"Authorization": "Bearer " + device["token"]},
    )
    assert response.status_code == 429
    assert allow_sample(key, now + 1)
