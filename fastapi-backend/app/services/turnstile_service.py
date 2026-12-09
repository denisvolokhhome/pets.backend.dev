"""Cloudflare Turnstile verification for anonymous auth forms.

The frontend sends the widget token in the ``X-Turnstile-Token`` header, so request
bodies and schemas stay unchanged. With ``ENABLE_TURNSTILE`` off every check passes;
with it on, a missing or rejected token -- or Cloudflare being unreachable -- is a
400 ``captcha_failed`` (fail closed).
"""
import logging
from typing import Optional

import httpx
from fastapi import HTTPException, Request, status

from app.config import Settings
from app.middleware.rate_limiter import client_ip

logger = logging.getLogger(__name__)

settings = Settings()

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TOKEN_HEADER = "X-Turnstile-Token"
FAILED_DETAIL = "captcha_failed"
TIMEOUT_SECONDS = 5.0
MAX_TOKEN_LENGTH = 2048  # Cloudflare's documented maximum


def turnstile_enabled() -> bool:
    return settings.enable_turnstile


def _http_client() -> httpx.AsyncClient:
    """Factory so tests can swap in an httpx.MockTransport."""
    return httpx.AsyncClient(timeout=TIMEOUT_SECONDS)


async def verify_token(token: Optional[str], remote_ip: Optional[str] = None) -> bool:
    """True when the token passes siteverify (or the feature is off)."""
    if not turnstile_enabled():
        return True
    if not token or len(token) > MAX_TOKEN_LENGTH:
        return False
    if not settings.turnstile_secret_key:
        logger.error("ENABLE_TURNSTILE is on but TURNSTILE_SECRET_KEY is empty; rejecting")
        return False

    data = {"secret": settings.turnstile_secret_key, "response": token}
    if remote_ip:
        data["remoteip"] = remote_ip
    try:
        async with _http_client() as client:
            resp = await client.post(SITEVERIFY_URL, data=data)
        resp.raise_for_status()
        result = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Turnstile siteverify failed (%s); rejecting", exc.__class__.__name__)
        return False

    if result.get("success") is True:
        return True
    logger.info("Turnstile rejected token: %s", result.get("error-codes"))
    return False


async def require_turnstile(request: Request) -> None:
    """FastAPI dependency: 400 captcha_failed unless the request carries a valid token."""
    if not turnstile_enabled():
        return
    if not await verify_token(request.headers.get(TOKEN_HEADER), client_ip(request)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=FAILED_DETAIL)


async def require_turnstile_for_login(request: Request) -> None:
    """Applied to the fastapi-users JWT router, which also serves /logout: guard login only."""
    if request.url.path.endswith("/login"):
        await require_turnstile(request)
