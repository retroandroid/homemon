from fastapi.testclient import TestClient

from homemon.web import app as web


def test_web_index_and_proxy_boundary(monkeypatch):
    calls = []
    monkeypatch.setenv("HOMEMON_SETUP_KEY", "pairing-only")

    class Client:
        def __init__(self, *, timeout, headers):
            assert timeout == 5
            assert headers == {"Authorization": "Bearer server-only"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url):
            calls.append(url)
            return web.httpx.Response(
                200, json=[], request=web.httpx.Request("GET", url)
            )

        async def post(self, url, *, json):
            calls.append((url, json))
            return web.httpx.Response(
                201,
                json={"id": "fixture", "token": "device-only"},
                request=web.httpx.Request("POST", url),
            )

    monkeypatch.setattr(web.httpx, "AsyncClient", Client)
    with TestClient(
        web.create_app("http://127.0.0.1:8000", "server-only"),
        base_url="http://localhost",
    ) as c:
        page = c.get("/")
        assert page.status_code == 200
        assert "server-only" not in page.text
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert c.get("/assets/dashboard.js").status_code == 200
        assert c.get("/data/devices").status_code == 403
        browser = {"x-homemon-dashboard": "1"}
        assert (
            c.get(
                "/data/devices", headers={**browser, "sec-fetch-site": "cross-site"}
            ).status_code
            == 403
        )
        assert (
            c.get(
                "/data/devices", headers={**browser, "host": "example.com"}
            ).status_code
            == 400
        )
        assert c.post("/data/devices", headers=browser).status_code == 405
        assert c.get("/data/devices", headers=browser).json() == []
        assert calls == ["http://127.0.0.1:8000/v1/devices"]

        body = {"name": "Laptop"}
        assert c.post("/data/enrollment", headers=browser, json=body).status_code == 401
        admin = {**browser, "Authorization": "Bearer server-only"}
        assert (
            c.post(
                "/data/enrollment",
                headers={**admin, "sec-fetch-site": "cross-site"},
                json=body,
            ).status_code
            == 403
        )
        created = c.post("/data/enrollment", headers=admin, json=body)
        assert created.status_code == 201
        assert created.json() == {"id": "fixture", "token": "device-only"}
        assert created.headers["cache-control"] == "no-store"
        assert calls[-1] == ("http://127.0.0.1:8000/v1/devices", body)

        paired = c.post("/pair/request", headers=browser, json=body).json()
        key = paired["id"]
        assert c.get("/data/pairings", headers=browser).json() == [
            {"id": key, "name": "Laptop"}
        ]
        url = f"/pair/status/{key}"
        assert c.post(url, headers=browser).status_code == 404
        assert (
            c.post(f"/data/pairings/{key}/approve", headers=browser).status_code == 401
        )
        operator = {**browser, "X-HomeMon-Setup": "pairing-only"}
        assert (
            c.post("/data/enrollment", headers=operator, json=body).status_code == 401
        )
        approved = c.post(f"/data/pairings/{key}/approve", headers=operator)
        assert approved.json() == {"status": "approved"}
        assert c.get("/data/pairings", headers=browser).json() == []
        sender = {**browser, "Authorization": "Bearer " + paired["ticket"]}
        assert c.post(url, headers=sender).json() == {
            "status": "approved",
            "id": "fixture",
            "token": "device-only",
        }
        assert c.post(url, headers=sender).status_code == 404
