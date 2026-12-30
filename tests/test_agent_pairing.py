import hashlib
import ssl

import pytest

from homemon.agent import pairing


def test_pairing_rejects_changed_certificate_before_sending_credentials(monkeypatch):
    class Response:
        content = b"untrusted"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(pairing.httpx, "get", lambda *args, **kwargs: Response())

    def no_connection(*args, **kwargs):
        raise AssertionError(
            "A pairing connection must never start before checking the pin"
        )

    monkeypatch.setattr(pairing.httpx, "Client", no_connection)
    with pytest.raises(ValueError, match="certificate changed"):
        pairing.bootstrap("https://192.168.1.10:8443", "0" * 64)


def test_verified_pairing_uses_tls_and_persists_credentials(monkeypatch, tmp_path):
    from types import SimpleNamespace

    pem = b"root certificate fixture"
    identity, ca = tmp_path / "joined.json", tmp_path / "pair-ca.pem"
    monkeypatch.setattr(pairing, "IDENTITY", identity)
    monkeypatch.setattr(pairing, "CA", ca)

    def response(**data):
        result = SimpleNamespace(json=lambda: data)
        result.raise_for_status = lambda: result
        return result

    public = response()
    public.content = pem
    monkeypatch.setattr(pairing.httpx, "get", lambda *args, **kwargs: public)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    monkeypatch.setattr(ssl, "create_default_context", lambda *, cadata: context)
    monkeypatch.setattr(pairing.time, "sleep", lambda _: None)

    class Client:
        def __init__(self, **options):
            assert options["verify"] is context

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def post(self, path, *, headers, **kwargs):
            if path == "/pair/request":
                return response(id="a" * 24, ticket="private-ticket")
            assert headers["Authorization"] == "Bearer private-ticket"
            return response(
                status="approved",
                id="728f68f5-c874-4f5c-a59e-7650e242d627",
                token="device-token",
            )

    monkeypatch.setattr(pairing.httpx, "Client", Client)
    pairing.bootstrap("https://192.168.1.10:8443", hashlib.sha256(pem).hexdigest())
    assert ca.read_bytes() == pem
    assert identity.stat().st_mode & 0o777 == 0o600
    assert "device-token" in identity.read_text()
