from fastapi.testclient import TestClient

from homemon.web import app as web


def test_web_index_and_proxy_boundary(monkeypatch):
    calls = []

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
