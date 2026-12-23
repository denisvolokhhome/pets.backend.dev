"""GeocodingService: offline ZIP table first, guarded Nominatim fallback."""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.config import Settings
from app.schemas.geocoding import Address, Coordinates
from app.services import geocoding_service as geo
from app.services.geocoding_service import GeocodingService

LONDON = (51.5074, -0.1278)  # outside the ZIP table -> Nominatim fallback


@pytest.fixture
def mock_settings():
    settings = MagicMock(spec=Settings)
    settings.nominatim_url = "https://nominatim.example"
    settings.nominatim_user_agent = "Breedly/1.0 (+https://breedly.us)"
    settings.nominatim_timeout_seconds = 3.0
    settings.nominatim_cooldown_seconds = 300
    settings.geocoding_rate_limit = 1.0
    settings.geocoding_cache_ttl = 86400
    return settings


@pytest.fixture
def mock_redis():
    redis_mock = AsyncMock()
    redis_mock.get = AsyncMock(return_value=None)
    redis_mock.setex = AsyncMock()
    return redis_mock


@pytest.fixture
def no_network():
    """Fail the test if anything tries to reach Nominatim."""
    with patch("httpx.AsyncClient", side_effect=AssertionError("network call")) as m:
        yield m


def nominatim_returns(*, json=None, status=200, exc=None):
    """Patch httpx.AsyncClient so GET returns the given response (or raises)."""
    response = httpx.Response(
        status, json=json, request=httpx.Request("GET", "https://nominatim.example/x")
    )
    client = MagicMock()
    client.get = AsyncMock(side_effect=exc) if exc else AsyncMock(return_value=response)
    patcher = patch("httpx.AsyncClient")
    mock_cls = patcher.start()
    mock_cls.return_value.__aenter__.return_value = client
    return patcher, mock_cls, client


@pytest.fixture
def nominatim():
    patchers = []

    def _install(**kwargs):
        patcher, mock_cls, client = nominatim_returns(**kwargs)
        patchers.append(patcher)
        return mock_cls, client

    yield _install
    for p in patchers:
        p.stop()


class TestGeocodeZipOffline:
    @pytest.mark.parametrize(
        "zip_code, lat, lon",
        [("10001", 40.7484, -73.9967), ("59001", 45.5154, -109.4692)],
    )
    async def test_known_zip_resolves_without_network(
        self, mock_settings, mock_redis, no_network, zip_code, lat, lon
    ):
        result = await GeocodingService(mock_settings, mock_redis).geocode_zip(zip_code)

        assert result == Coordinates(latitude=lat, longitude=lon)
        no_network.assert_not_called()
        mock_redis.get.assert_not_called()

    async def test_unknown_zip_is_404_without_network(self, mock_settings, no_network):
        with pytest.raises(HTTPException) as exc_info:
            await GeocodingService(mock_settings).geocode_zip("00000")

        assert exc_info.value.status_code == 404
        assert "00000" in exc_info.value.detail
        no_network.assert_not_called()

    @pytest.mark.parametrize("bad", ["1234", "abcde", "123456", ""])
    async def test_malformed_zip_is_400(self, mock_settings, no_network, bad):
        with pytest.raises(HTTPException) as exc_info:
            await GeocodingService(mock_settings).geocode_zip(bad)
        assert exc_info.value.status_code == 400

    async def test_zip_works_while_nominatim_is_blocked(self, mock_settings, no_network):
        geo.nominatim_guard.block(3600)

        result = await GeocodingService(mock_settings).geocode_zip("10001")

        assert result.latitude == pytest.approx(40.7484)


class TestReverseGeocode:
    async def test_us_point_resolves_offline(self, mock_settings, no_network):
        result = await GeocodingService(mock_settings).reverse_geocode(40.7484, -73.9967)

        assert result == Address(
            zip_code="10001", city="New York", state="New York", country="United States"
        )
        no_network.assert_not_called()

    async def test_outside_us_falls_back_to_nominatim(self, mock_settings, mock_redis, nominatim):
        mock_cls, client = nominatim(json={"address": {
            "postcode": "WC2N 5DU", "city": "London", "state": "England",
            "country": "United Kingdom",
        }})

        result = await GeocodingService(mock_settings, mock_redis).reverse_geocode(*LONDON)

        assert result.city == "London"
        assert result.zip_code == "WC2N 5DU"
        _, kwargs = client.get.call_args
        assert kwargs["headers"] == {"User-Agent": "Breedly/1.0 (+https://breedly.us)"}
        assert kwargs["params"]["format"] == "json"
        mock_cls.assert_called_once_with(timeout=3.0)
        mock_redis.setex.assert_called_once()

    async def test_fallback_uses_cache(self, mock_settings, mock_redis, no_network):
        mock_redis.get = AsyncMock(return_value='{"address": {"city": "London"}}')

        result = await GeocodingService(mock_settings, mock_redis).reverse_geocode(*LONDON)

        assert result.city == "London"
        no_network.assert_not_called()

    @pytest.mark.parametrize("lat, lon", [(100, 0), (-91, 0), (0, 200), (0, -181)])
    async def test_invalid_coordinates(self, mock_settings, lat, lon):
        with pytest.raises(HTTPException) as exc_info:
            await GeocodingService(mock_settings).reverse_geocode(lat, lon)
        assert exc_info.value.status_code == 400

    async def test_partial_nominatim_address(self, mock_settings, nominatim):
        nominatim(json={"address": {"town": "Small Town", "country": "Canada"}})

        result = await GeocodingService(mock_settings).reverse_geocode(*LONDON)

        assert result.city == "Small Town"
        assert result.zip_code is None


class TestNominatimFailures:
    @pytest.mark.parametrize("status", [400, 404])
    async def test_query_rejection_does_not_pause_nominatim(
        self, mock_settings, nominatim, status
    ):
        _, client = nominatim(status=status, json={})

        for _ in range(2):
            with pytest.raises(HTTPException) as exc_info:
                await GeocodingService(mock_settings).reverse_geocode(*LONDON)
            assert exc_info.value.status_code == 404

        assert client.get.call_count == 2

    async def test_unable_to_geocode_is_404(self, mock_settings, nominatim):
        nominatim(json={"error": "Unable to geocode"})
        with pytest.raises(HTTPException) as exc_info:
            await GeocodingService(mock_settings).reverse_geocode(*LONDON)
        assert exc_info.value.status_code == 404

    @pytest.mark.parametrize("status", [403, 429, 500, 503, 629])
    async def test_refusal_becomes_503_with_retry_after(self, mock_settings, nominatim, status):
        nominatim(status=status, json={})

        with pytest.raises(HTTPException) as exc_info:
            await GeocodingService(mock_settings).reverse_geocode(*LONDON)

        assert exc_info.value.status_code == 503
        assert exc_info.value.headers["Retry-After"] == "300"

    @pytest.mark.parametrize(
        "exc",
        [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.ConnectError("c")],
    )
    async def test_transport_errors_become_503(self, mock_settings, nominatim, exc):
        nominatim(exc=exc)

        with pytest.raises(HTTPException) as exc_info:
            await GeocodingService(mock_settings).reverse_geocode(*LONDON)

        assert exc_info.value.status_code == 503

    async def test_non_json_body_becomes_503(self, mock_settings):
        response = httpx.Response(
            200, text="<html>blocked</html>",
            request=httpx.Request("GET", "https://nominatim.example/x"),
        )
        with patch("httpx.AsyncClient") as mock_cls:
            mock_cls.return_value.__aenter__.return_value.get = AsyncMock(return_value=response)
            with pytest.raises(HTTPException) as exc_info:
                await GeocodingService(mock_settings).reverse_geocode(*LONDON)
        assert exc_info.value.status_code == 503

    async def test_cooldown_skips_nominatim_after_failure(self, mock_settings, nominatim):
        _, client = nominatim(status=629, json={})

        # A new service per call, as each request builds its own: the
        # cooldown must be process-wide.
        for _ in range(3):
            with pytest.raises(HTTPException):
                await GeocodingService(mock_settings).reverse_geocode(*LONDON)

        assert client.get.call_count == 1

    async def test_cache_errors_degrade_gracefully(self, mock_settings, mock_redis, nominatim):
        mock_redis.get = AsyncMock(side_effect=Exception("redis down"))
        mock_redis.setex = AsyncMock(side_effect=Exception("redis down"))
        nominatim(json={"address": {"city": "London"}})

        result = await GeocodingService(mock_settings, mock_redis).reverse_geocode(*LONDON)

        assert result.city == "London"


class TestRateLimit:
    def test_slots_are_spaced_by_rate(self):
        guard = geo._NominatimGuard()
        assert guard.reserve(1.0) == 0
        assert guard.reserve(1.0) == pytest.approx(1.0, abs=0.05)
        assert guard.reserve(1.0) == pytest.approx(2.0, abs=0.05)

    async def test_rate_is_split_across_workers(self, mock_settings, nominatim, monkeypatch):
        monkeypatch.setenv("WEB_CONCURRENCY", "2")
        nominatim(json={"address": {"city": "London"}})

        await GeocodingService(mock_settings).reverse_geocode(*LONDON)

        # 1 req/s over 2 workers: this worker's next slot is 2 s away.
        assert geo.nominatim_guard.next_slot - geo.time.monotonic() == pytest.approx(2.0, abs=0.1)

    def test_full_queue_raises_instead_of_waiting(self):
        guard = geo._NominatimGuard()
        for _ in range(3):
            guard.reserve(1.0)
        with pytest.raises(geo.NominatimUnavailableError):
            guard.reserve(1.0)


class TestGeocodeLocation:
    @pytest.mark.parametrize(
        "country", ["USA", "United States", "us", " U.S.A. ", "Puerto Rico", "", None]
    )
    async def test_us_location_uses_zip_table(self, mock_settings, no_network, country):
        result = await GeocodingService(mock_settings).geocode_location(
            zipcode="10001-1234", country=country
        )
        assert result == Coordinates(latitude=40.7484, longitude=-73.9967)

    async def test_unknown_us_zip_is_none_without_network(self, mock_settings, no_network):
        result = await GeocodingService(mock_settings).geocode_location(
            zipcode="00000", country="USA"
        )
        assert result is None

    async def test_non_us_location_queries_city_level_only(self, mock_settings, nominatim):
        _, client = nominatim(json=[{"lat": "52.52", "lon": "13.405"}])

        result = await GeocodingService(mock_settings).geocode_location(
            zipcode="10115", country="Germany", city=" Berlin ", state=None
        )

        assert result == Coordinates(latitude=52.52, longitude=13.405)
        _, kwargs = client.get.call_args
        assert kwargs["params"]["q"] == "Berlin, 10115, Germany"

    async def test_us_location_without_zip_falls_back(self, mock_settings, nominatim):
        _, client = nominatim(json=[{"lat": "40.7", "lon": "-74.0"}])

        await GeocodingService(mock_settings).geocode_location(
            zipcode="N/A", country="USA", city="New York", state="NY"
        )

        assert client.get.call_args.kwargs["params"]["q"] == "New York, NY, N/A, USA"

    async def test_no_match_is_none(self, mock_settings, nominatim):
        nominatim(json=[])
        result = await GeocodingService(mock_settings).geocode_location(
            zipcode="M5V 3L9", country="Canada", city="Toronto"
        )
        assert result is None

    async def test_query_is_capped(self, mock_settings, nominatim):
        _, client = nominatim(json=[])
        await GeocodingService(mock_settings).geocode_location(
            zipcode=None, country="Germany", city="x" * 1000
        )
        assert len(client.get.call_args.kwargs["params"]["q"]) == geo._MAX_QUERY_LENGTH

    async def test_nothing_to_query_skips_network(self, mock_settings, no_network):
        result = await GeocodingService(mock_settings).geocode_location(
            zipcode=None, country=" "
        )
        assert result is None

    async def test_nominatim_down_is_503(self, mock_settings, nominatim):
        nominatim(status=629, json={})
        with pytest.raises(HTTPException) as exc_info:
            await GeocodingService(mock_settings).geocode_location(
                zipcode="10115", country="Germany", city="Berlin"
            )
        assert exc_info.value.status_code == 503
