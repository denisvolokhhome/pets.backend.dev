"""ENABLE_TURNSTILE on: protected auth endpoints need a valid X-Turnstile-Token header."""
import httpx
import pytest

from app.services import turnstile_service as ts

GOOD = "good-token"


@pytest.fixture
def turnstile_on(monkeypatch):
    monkeypatch.setattr(ts.settings, "enable_turnstile", True)
    monkeypatch.setattr(ts.settings, "turnstile_secret_key", "1x0000000000000000000000000000000AA")

    def handler(request: httpx.Request) -> httpx.Response:
        token = dict(httpx.QueryParams(request.content.decode())).get("response")
        return httpx.Response(200, json={"success": token == GOOD})

    monkeypatch.setattr(
        ts, "_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


REGISTER = {"email": "captcha@example.com", "password": "SecurePassword123!", "name": "Cap Tcha"}


@pytest.mark.asyncio
async def test_register_without_token_rejected(unauthenticated_client, turnstile_on):
    r = await unauthenticated_client.post("/api/auth/register", json=REGISTER)
    assert r.status_code == 400
    assert r.json()["detail"] == "captcha_failed"


@pytest.mark.asyncio
async def test_register_with_bad_token_rejected(unauthenticated_client, turnstile_on):
    r = await unauthenticated_client.post(
        "/api/auth/register", json=REGISTER, headers={ts.TOKEN_HEADER: "nope"})
    assert r.status_code == 400
    assert r.json()["detail"] == "captcha_failed"


@pytest.mark.asyncio
async def test_register_with_valid_token(unauthenticated_client, turnstile_on):
    r = await unauthenticated_client.post(
        "/api/auth/register", json=REGISTER, headers={ts.TOKEN_HEADER: GOOD})
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_pet_seeker_register_protected(unauthenticated_client, turnstile_on):
    r = await unauthenticated_client.post("/api/auth/register/pet-seeker", json=REGISTER)
    assert r.status_code == 400
    assert r.json()["detail"] == "captcha_failed"


@pytest.mark.asyncio
async def test_login_requires_token(unauthenticated_client, turnstile_on, test_breeder):
    creds = {"username": test_breeder.email, "password": "testpass123"}
    r = await unauthenticated_client.post("/api/auth/jwt/login", data=creds)
    assert r.status_code == 400
    assert r.json()["detail"] == "captcha_failed"

    r = await unauthenticated_client.post(
        "/api/auth/jwt/login", data=creds, headers={ts.TOKEN_HEADER: GOOD})
    assert r.status_code == 200, r.text
    assert "access_token" in r.json()


@pytest.mark.asyncio
async def test_forgot_password_requires_token(unauthenticated_client, turnstile_on):
    body = {"email": "nobody@example.com"}
    r = await unauthenticated_client.post("/api/auth/forgot-password", json=body)
    assert r.status_code == 400
    assert r.json()["detail"] == "captcha_failed"

    r = await unauthenticated_client.post(
        "/api/auth/forgot-password", json=body, headers={ts.TOKEN_HEADER: GOOD})
    assert r.status_code == 202


@pytest.mark.asyncio
async def test_flag_off_needs_no_token(unauthenticated_client, test_breeder):
    assert ts.settings.enable_turnstile is False
    r = await unauthenticated_client.post(
        "/api/auth/jwt/login", data={"username": test_breeder.email, "password": "testpass123"})
    assert r.status_code == 200
