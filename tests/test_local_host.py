import json

from homemon.agent.local_host import enroll


def test_server_reports_alongside_laptop_and_reuses_identity(client, admin, tmp_path):
    identity = tmp_path / "identity.json"
    client.headers.update(admin)
    enroll(identity, client, "Main host")
    server = json.loads(identity.read_text())
    enroll(identity, client, "Main host")
    assert server == json.loads(identity.read_text())
    assert identity.stat().st_mode & 0o777 == 0o600

    laptop = client.post("/v1/devices", json={"name": "Test laptop"}).json()
    for device, load in [(server, 3), (laptop, 20)]:
        result = client.post(
            f"/v1/devices/{device['id']}/samples",
            json={
                "boot_id": "fixture",
                "uptime_s": 100,
                "specs": {},
                "readings": {
                    "cpu.utilization": {"value": load, "unit": "%", "source": "fixture"}
                },
                "interfaces": [],
            },
            headers={"Authorization": f"Bearer {device['token']}"},
        )
        assert result.status_code == 200, result.text
    devices = client.get("/v1/devices").json()
    assert {
        d["name"]: d["latest"]["readings"]["cpu.utilization"]["value"] for d in devices
    } == {
        "Main host": 3,
        "Test laptop": 20,
    }
