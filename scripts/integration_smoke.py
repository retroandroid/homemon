from fastapi.testclient import TestClient

from homemon.api.app import app
from homemon.api.config import settings
from homemon.shared.schema import Sample

with TestClient(app) as client:
    admin = {"Authorization": f"Bearer {settings.admin_token}"}
    device = client.post(
        "/v1/devices", json={"name": "CI fixture"}, headers=admin
    ).json()
    body = Sample(
        boot_id="CI", uptime_s=1, specs={}, readings={}, interfaces=[]
    ).model_dump(mode="json")
    headers = {"Authorization": f"Bearer {device['token']}"}
    path = f"/v1/devices/{device['id']}/samples"
    assert client.post(path, json=body, headers=headers).json()["status"] == "accepted"
    assert client.post(path, json=body, headers=headers).json()["status"] == "duplicate"
    assert (
        len(client.get(f"/v1/devices/{device['id']}/history", headers=admin).json())
        == 1
    )
    assert client.get("/health/ready").status_code == 200
