"""Geocoding: offline US ZIP table first, Nominatim only as a guarded fallback.

- ``geocode_zip`` answers from the bundled ZIP table (``zip_table``) and never
  touches the network.
- ``reverse_geocode`` answers from the nearest ZIP centroid when the point is
  in the US and falls back to Nominatim elsewhere.
- ``geocode_location`` (a saved Location's address) uses the ZIP table for US
  addresses and a city/postcode-level Nominatim query otherwise.

Every Nominatim call goes through ``NominatimClient``: identifying User-Agent,
at most ``geocoding_rate_limit`` requests per second across all uvicorn
workers (each worker gets an equal share), Redis caching, a short timeout, and a cooldown after a refusal or failure so a
blocked upstream is not hammered. Any upstream problem surfaces as a 503 with
``Retry-After``, never 502/504 (Cloudflare replaces those with its own error
page, which has no CORS headers, so the browser only sees "status 0").
"""

import asyncio
import json
import logging
import os
import time
from typing import Any, Optional

import httpx
from fastapi import HTTPException
from redis.asyncio import Redis

from app.config import Settings
from app.schemas.geocoding import Address, Coordinates
from app.services.zip_table import ZipTable, get_zip_table, normalize_us_zip

logger = logging.getLogger(__name__)

# httpx logs every request URL at INFO; Nominatim query strings carry users'
# coordinates and addresses, which do not belong in the logs.
logging.getLogger("httpx").setLevel(logging.WARNING)

# Nearest ZIP centroid farther than this is treated as "not in the US".
REVERSE_MAX_DISTANCE_KM = 25.0

# Requests that would have to queue longer than this for a rate-limit slot get
# a 503 instead of piling up behind a 1 req/s limit.
MAX_QUEUE_WAIT_SECONDS = 2.0

UNAVAILABLE_DETAIL = "Location lookup is temporarily unavailable. Please try again later."

# Upstream answers that mean "blocked, too fast or down": back off.
# Other 4xx concern one query only and must not switch Nominatim off.
_BACKOFF_STATUSES = {403, 429, 629}

_MAX_QUERY_LENGTH = 200

# Country values that mean "use the US ZIP table" for a saved location.
US_COUNTRY_NAMES = {
    "us", "usa", "u.s.", "u.s.a.", "united states", "united states of america",
    "puerto rico", "guam", "u.s. virgin islands", "us virgin islands",
    "american samoa", "northern mariana islands",
}


def _worker_count() -> int:
    """Uvicorn workers sharing our IP (WEB_CONCURRENCY, as in deploy/Dockerfile)."""
    try:
        return max(1, int(os.environ.get("WEB_CONCURRENCY", "1")))
    except ValueError:
        return 1


class NominatimUnavailableError(Exception):
    """Nominatim could not answer (refused, failed, cooling down or busy)."""

    def __init__(self, reason: str, retry_after: int):
        super().__init__(reason)
        self.retry_after = max(1, retry_after)


class _NominatimGuard:
    """Process-wide rate limit and cooldown state.

    ``GeocodingService`` is built per request, so this lives at module level.
    Slots are reserved synchronously (no awaits between read and write), which
    is safe on a single event loop and does not bind to any loop.
    """

    def __init__(self) -> None:
        self.next_slot = 0.0
        self.blocked_until = 0.0

    def reset(self) -> None:
        self.next_slot = 0.0
        self.blocked_until = 0.0

    def reserve(self, rate_per_second: float) -> float:
        """Reserve the next request slot; return seconds to wait for it."""
        now = time.monotonic()
        if now < self.blocked_until:
            raise NominatimUnavailableError("cooling down", int(self.blocked_until - now) + 1)
        start = max(now, self.next_slot)
        wait = start - now
        if wait > MAX_QUEUE_WAIT_SECONDS:
            raise NominatimUnavailableError("rate limit queue full", int(wait) + 1)
        self.next_slot = start + 1.0 / rate_per_second
        return wait

    def block(self, seconds: int) -> None:
        self.blocked_until = max(self.blocked_until, time.monotonic() + seconds)


nominatim_guard = _NominatimGuard()


class NominatimClient:
    """Rate-limited, cached Nominatim access.

    ``get`` returns the parsed JSON, or None when Nominatim rejected this one
    query (a 4xx other than a refusal). Raises ``NominatimUnavailableError``
    when Nominatim is refusing, failing, cooling down or busy.
    """

    def __init__(self, settings: Settings, redis_client: Optional[Redis] = None):
        self.settings = settings
        self.redis_client = redis_client

    async def get(self, path: str, params: dict[str, Any], cache_key: str) -> Any:
        cached = await self._cache_get(cache_key)
        if cached is not None:
            return cached

        wait = nominatim_guard.reserve(self.settings.geocoding_rate_limit / _worker_count())
        if wait > 0:
            await asyncio.sleep(wait)

        cooldown = self.settings.nominatim_cooldown_seconds
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.nominatim_timeout_seconds
            ) as client:
                response = await client.get(
                    f"{self.settings.nominatim_url}{path}",
                    params={**params, "format": "json"},
                    headers={"User-Agent": self.settings.nominatim_user_agent},
                )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status in _BACKOFF_STATUSES or status >= 500:
                # Blocked, too fast or down: back off instead of retrying on
                # the next user request.
                logger.error("Nominatim %s answered HTTP %s; pausing it", path, status)
                nominatim_guard.block(cooldown)
                raise NominatimUnavailableError(f"HTTP {status}", cooldown) from e
            logger.warning("Nominatim %s rejected a query with HTTP %s", path, status)
            return None
        except (httpx.HTTPError, ValueError) as e:
            logger.error("Nominatim %s failed: %s: %s", path, type(e).__name__, e)
            nominatim_guard.block(cooldown)
            raise NominatimUnavailableError(type(e).__name__, cooldown) from e

        await self._cache_set(cache_key, data)
        return data

    async def _cache_get(self, key: str) -> Any:
        if not self.redis_client:
            return None
        try:
            cached = await self.redis_client.get(key)
            return json.loads(cached) if cached else None
        except Exception as e:
            logger.warning("Geocoding cache read error: %s", e)
            return None

    async def _cache_set(self, key: str, data: Any) -> None:
        if not self.redis_client:
            return
        try:
            await self.redis_client.setex(
                key, self.settings.geocoding_cache_ttl, json.dumps(data)
            )
        except Exception as e:
            logger.warning("Geocoding cache write error: %s", e)


def _unavailable(e: NominatimUnavailableError) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail=UNAVAILABLE_DETAIL,
        headers={"Retry-After": str(e.retry_after)},
    )


async def _zip_table_off_loop() -> ZipTable:
    # The first call parses the gzip file (~0.5 s); keep that off the event loop.
    return await asyncio.to_thread(get_zip_table)


class GeocodingService:
    """Geocoding operations: offline ZIP table, Nominatim fallback."""

    def __init__(self, settings: Settings, redis_client: Optional[Redis] = None):
        self.settings = settings
        self.nominatim = NominatimClient(settings, redis_client)

    async def geocode_zip(self, zip_code: str) -> Coordinates:
        """Coordinates of a US ZIP code's centroid, from the offline table.

        Raises:
            HTTPException 400: not a 5-digit ZIP (ZIP+4 is accepted).
            HTTPException 404: ZIP code not in the table.
        """
        normalized = normalize_us_zip(zip_code)
        if normalized is None:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid ZIP code format: {zip_code}. Must be 5 digits."
            )
        record = (await _zip_table_off_loop()).lookup(normalized)
        if record is None:
            raise HTTPException(status_code=404, detail=f"ZIP code {normalized} not found")
        return Coordinates(latitude=record.latitude, longitude=record.longitude)

    async def reverse_geocode(self, latitude: float, longitude: float) -> Address:
        """Address for coordinates: nearest US ZIP, else Nominatim.

        Raises:
            HTTPException 400: coordinates out of range.
            HTTPException 503: point is outside the ZIP table and Nominatim
                is unavailable.
        """
        if not (-90 <= latitude <= 90):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid latitude: {latitude}. Must be between -90 and 90."
            )
        if not (-180 <= longitude <= 180):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid longitude: {longitude}. Must be between -180 and 180."
            )

        record = (await _zip_table_off_loop()).nearest(latitude, longitude, REVERSE_MAX_DISTANCE_KM)
        if record is not None:
            return Address(
                zip_code=record.zip_code,
                city=record.city,
                state=record.state,
                country="United States",
            )

        # ~11 m precision is plenty for a cache key.
        cache_key = f"geocode:reverse:{round(latitude, 4)}:{round(longitude, 4)}"
        try:
            data = await self.nominatim.get(
                "/reverse", {"lat": latitude, "lon": longitude}, cache_key
            )
        except NominatimUnavailableError as e:
            raise _unavailable(e) from e

        address = data.get("address") if isinstance(data, dict) else None
        if not address:  # None, or Nominatim's {"error": "Unable to geocode"}
            raise HTTPException(status_code=404, detail="No address found for these coordinates")
        return Address(
            zip_code=address.get("postcode"),
            city=address.get("city") or address.get("town") or address.get("village"),
            state=address.get("state"),
            country=address.get("country"),
        )

    async def geocode_location(
        self,
        *,
        zipcode: Optional[str],
        country: Optional[str],
        city: Optional[str] = None,
        state: Optional[str] = None,
    ) -> Optional[Coordinates]:
        """Coordinates for a saved location, or None if it cannot be placed.

        US locations (blank country or a US/territory name, with a US ZIP) use
        the offline table and never touch the network; an unknown ZIP gives
        None. Anything else asks Nominatim for city/state/postcode/country.
        The street address is deliberately left out: the result has ZIP-level
        precision, as before, and a breeder's street never leaves the server.

        Raises:
            HTTPException 503: the Nominatim fallback is unavailable.
        """
        us_zip = normalize_us_zip(zipcode)
        if us_zip and (country or "").strip().lower() in US_COUNTRY_NAMES | {""}:
            record = (await _zip_table_off_loop()).lookup(us_zip)
            if record is None:
                return None
            return Coordinates(latitude=record.latitude, longitude=record.longitude)
        query = ", ".join(p.strip() for p in (city, state, zipcode, country) if p and p.strip())
        return await self._geocode_free_text(query)

    async def _geocode_free_text(self, query: str) -> Optional[Coordinates]:
        query = " ".join(query.split())[:_MAX_QUERY_LENGTH]
        if not query:
            return None
        cache_key = f"geocode:address:{query.lower()}"
        try:
            data = await self.nominatim.get("/search", {"q": query, "limit": 1}, cache_key)
        except NominatimUnavailableError as e:
            raise _unavailable(e) from e
        try:
            return Coordinates(latitude=float(data[0]["lat"]), longitude=float(data[0]["lon"]))
        except (IndexError, KeyError, TypeError, ValueError):
            return None
