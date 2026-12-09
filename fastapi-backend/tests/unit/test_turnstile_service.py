"""Cloudflare Turnstile verification with siteverify mocked (httpx.MockTransport)."""
import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.config import Settings
from app.services import turnstile_service as ts

SECRET = "1x0000000000000000000000000000000AA"


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(ts.settings, "enable_turnstile", True)
    monkeypatch.setattr(ts.settings, "turnstile_secret_key", SECRET)


def mock_siteverify(monkeypatch, handler):
    """Route siteverify calls to handler; returns the list of captured requests."""
    calls = []

    def recording(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    monkeypatch.setattr(
        ts, "_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(recording), timeout=ts.TIMEOUT_SECONDS),
    )
    return calls


def form(request: httpx.Request) -> dict:
    return dict(httpx.QueryParams(request.content.decode()))


def make_request(headers: dict, path: str = "/api/auth/register") -> Request:
    return Request({
        "type": "http", "method": "POST", "path": path, "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("203.0.113.7", 1234),
    })


def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv("ENABLE_TURNSTILE", raising=False)
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)
    s = Settings(_env_file=None)
    assert s.enable_turnstile is False
    assert s.turnstile_secret_key == ""


@pytest.mark.parametrize("raw,expected", [("true", True), ("True", True), ("1", True),
                                          ("false", False), ("", False)])
def test_flag_parsing(monkeypatch, raw, expected):
    monkeypatch.setenv("ENABLE_TURNSTILE", raw)
    assert Settings(_env_file=None).enable_turnstile is expected


@pytest.mark.asyncio
async def test_success(monkeypatch, enabled):
    calls = mock_siteverify(monkeypatch, lambda r: httpx.Response(200, json={"success": True}))
    assert await ts.verify_token("tok", "203.0.113.7") is True
    assert len(calls) == 1
    assert str(calls[0].url) == ts.SITEVERIFY_URL
    assert form(calls[0]) == {"secret": SECRET, "response": "tok", "remoteip": "203.0.113.7"}


@pytest.mark.asyncio
async def test_failure(monkeypatch, enabled):
    mock_siteverify(monkeypatch, lambda r: httpx.Response(
        200, json={"success": False, "error-codes": ["invalid-input-response"]}))
    assert await ts.verify_token("bad", None) is False


@pytest.mark.asyncio
async def test_missing_token_skips_network(monkeypatch, enabled):
    calls = mock_siteverify(monkeypatch, lambda r: httpx.Response(200, json={"success": True}))
    assert await ts.verify_token(None) is False
    assert await ts.verify_token("") is False
    assert calls == []


@pytest.mark.asyncio
async def test_network_error_fails_closed(monkeypatch, enabled):
    def boom(request):
        raise httpx.ConnectTimeout("timed out", request=request)
    mock_siteverify(monkeypatch, boom)
    assert await ts.verify_token("tok") is False


@pytest.mark.asyncio
async def test_cloudflare_5xx_fails_closed(monkeypatch, enabled):
    mock_siteverify(monkeypatch, lambda r: httpx.Response(503, text="unavailable"))
    assert await ts.verify_token("tok") is False


@pytest.mark.asyncio
async def test_empty_secret_fails_closed(monkeypatch, enabled):
    monkeypatch.setattr(ts.settings, "turnstile_secret_key", "")
    calls = mock_siteverify(monkeypatch, lambda r: httpx.Response(200, json={"success": True}))
    assert await ts.verify_token("tok") is False
    assert calls == []


@pytest.mark.asyncio
async def test_flag_off_skips(monkeypatch):
    monkeypatch.setattr(ts.settings, "enable_turnstile", False)
    calls = mock_siteverify(monkeypatch, lambda r: httpx.Response(200, json={"success": False}))
    assert await ts.verify_token(None) is True
    await ts.require_turnstile(make_request({}))  # no exception
    assert calls == []


@pytest.mark.asyncio
async def test_dependency_reads_header(monkeypatch, enabled):
    calls = mock_siteverify(monkeypatch, lambda r: httpx.Response(
        200, json={"success": form(r)["response"] == "good"}))
    await ts.require_turnstile(make_request({ts.TOKEN_HEADER: "good"}))
    with pytest.raises(HTTPException) as exc:
        await ts.require_turnstile(make_request({ts.TOKEN_HEADER: "bad"}))
    assert exc.value.status_code == 400
    assert exc.value.detail == "captcha_failed"
    with pytest.raises(HTTPException):
        await ts.require_turnstile(make_request({}))
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_login_guard_ignores_logout(monkeypatch, enabled):
    mock_siteverify(monkeypatch, lambda r: httpx.Response(200, json={"success": False}))
    await ts.require_turnstile_for_login(make_request({}, "/api/auth/jwt/logout"))
    with pytest.raises(HTTPException):
        await ts.require_turnstile_for_login(make_request({}, "/api/auth/jwt/login"))
