"""/api/geocode/*: offline ZIP lookup, clear errors, CORS on every response.

These endpoints need neither the database nor a user, so the app is driven
directly; Redis is overridden to None and Nominatim is patched.
"""

from unittest.mock import AsyncMock, patch

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_redis, settings
from app.main import app

ORIGIN = settings.get_allowed_origins_list()[0]


@pytest.fixture
async def client():
    async def no_redis():
        return None

    app.dependency_overrides[get_redis] = no_redis
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test", headers={"Origin": ORIGIN}
    ) as ac:
        yield ac
    app.dependency_overrides.pop(get_redis, None)


@pytest.fixture
def nominatim_blocked():
    """Nominatim answers 629 to everything, as it did on 2026-12-22."""
    response = httpx.Response(
        629, text="Too Many Requests",
        request=httpx.Request("GET", "https://nominatim.openstreetmap.org/x"),
    )
    with patch("httpx.AsyncClient") as mock_cls:
        get = AsyncMock(return_value=response)
        mock_cls.return_value.__aenter__.return_value.get = get
        yield get


def assert_cors(response):
    assert response.headers.get("access-control-allow-origin") == ORIGIN


@pytest.mark.parametrize(
    "zip_code, lat, lon",
    [("10001", 40.7484, -73.9967), ("59001", 45.5154, -109.4692)],
)
async def test_known_zip_resolves_while_nominatim_is_blocked(
    client, nominatim_blocked, zip_code, lat, lon
):
    response = await client.get("/api/geocode/zip", params={"zip": zip_code})

    assert response.status_code == 200
    assert response.json() == {"latitude": lat, "longitude": lon}
    assert_cors(response)
    nominatim_blocked.assert_not_called()


async def test_zip_plus_four_is_accepted(client):
    response = await client.get("/api/geocode/zip", params={"zip": "59001-0123"})
    assert response.status_code == 200
    assert response.json()["latitude"] == 45.5154


async def test_unknown_zip_is_404_with_cors(client, nominatim_blocked):
    response = await client.get("/api/geocode/zip", params={"zip": "00000"})

    assert response.status_code == 404
    assert response.json() == {"detail": "ZIP code 00000 not found", "error_code": "NOT_FOUND"}
    assert_cors(response)
    nominatim_blocked.assert_not_called()


@pytest.mark.parametrize("bad", ["1234", "abcde", "10001-12"])
async def test_malformed_zip_is_422_with_cors(client, bad):
    response = await client.get("/api/geocode/zip", params={"zip": bad})

    assert response.status_code == 422
    assert response.json()["error_code"] == "VALIDATION_ERROR"
    assert_cors(response)


async def test_reverse_us_point_is_offline(client, nominatim_blocked):
    response = await client.get("/api/geocode/reverse", params={"lat": 45.5154, "lon": -109.4692})

    assert response.status_code == 200
    assert response.json()["zip_code"] == "59001"
    nominatim_blocked.assert_not_called()


async def test_reverse_fallback_failure_is_503_with_cors_and_retry_after(
    client, nominatim_blocked
):
    response = await client.get("/api/geocode/reverse", params={"lat": 51.5074, "lon": -0.1278})

    assert response.status_code == 503
    assert response.headers["retry-after"] == str(settings.nominatim_cooldown_seconds)
    assert response.json()["error_code"] == "HTTP_503"
    assert_cors(response)

    # The cooldown keeps further requests off Nominatim; ZIP search still works.
    again = await client.get("/api/geocode/reverse", params={"lat": 51.5074, "lon": -0.1278})
    assert again.status_code == 503
    zip_response = await client.get("/api/geocode/zip", params={"zip": "10001"})
    assert zip_response.status_code == 200
    assert nominatim_blocked.call_count == 1
