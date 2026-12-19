"""Batbin log publishing is bounded and only accepts trusted HTTPS paste links."""
from tests.harness import run
from core import batbin


def test_batbin_publish_accepts_link_from_service_response(monkeypatch):
    calls = []

    class Response:
        status_code = 200
        headers = {}
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"url": "https://batbin.me/abc123"}

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response()

    monkeypatch.setattr(batbin.httpx, "AsyncClient", lambda **kwargs: Session())
    result = run(batbin.publish("sanitized log output"))
    assert result == "https://batbin.me/abc123"
    assert calls[0][1]["json"] == {"content": "sanitized log output"}


def test_batbin_publish_rejects_non_batbin_hosts(monkeypatch):
    class Response:
        status_code = 200
        headers = {}
        text = ""

        def raise_for_status(self):
            pass

        def json(self):
            return {"url": "https://evil.example/paste"}

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def post(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr(batbin.httpx, "AsyncClient", lambda **kwargs: Session())
    assert run(batbin.publish("sanitized log output")) is None
