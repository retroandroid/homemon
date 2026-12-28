"""Explicitly enroll a short-lived synthetic probe, ingest, read back, then revoke.

This is opt-in external traffic used only by configured deployment jobs.
"""

import os

import httpx

from homemon.agent.runner import validate_url
from homemon.shared.schema import Sample

url = os.environ["HOMEMON_URL"]
validate_url(url)
with httpx.Client(
    base_url=url,
    timeout=10,
    headers={"Authorization": "Bearer " + os.environ["HOMEMON_ADMIN_TOKEN"]},
) as client:
    client.get("/health/ready").raise_for_status()
    response = client.post(
        "/v1/devices", json={"name": "CI synthetic deployment probe"}
    )
    response.raise_for_status()
    device = response.json()
    try:
        # Empty measurements cannot be mistaken for real sensor telemetry.
        sample = Sample(
            boot_id="ci-synthetic-probe",
            uptime_s=0,
            specs={"mode": "synthetic deployment probe"},
            readings={},
            interfaces=[],
        )
        client.post(
            f"/v1/devices/{device['id']}/samples",
            json=sample.model_dump(mode="json"),
            headers={"Authorization": "Bearer " + device["token"]},
        ).raise_for_status()
        response = client.get(f"/v1/devices/{device['id']}/history")
        response.raise_for_status()
        assert response.json()[0]["sample_id"] == str(sample.sample_id)
    finally:
        client.delete(f"/v1/devices/{device['id']}").raise_for_status()
