# Geocoding Service

`app/services/geocoding_service.py` turns US ZIP codes into coordinates without
any network call, and keeps Nominatim (OpenStreetMap) only as a guarded fallback.

## Why

On 2026-12-22 nominatim.openstreetmap.org started answering HTTP 629 to every
request from our IP. Our User-Agent (`BreedyPetSearch/1.0`) carried no contact,
which the Nominatim usage policy requires. Every uncached `/api/geocode/zip`
became a 502, which Cloudflare replaced with its own error page without CORS
headers, so the browser showed "CORS error" / "0 Unknown Error" and ZIP search
on breedly.us stopped working.

## What answers what

| Call | Source | Network |
|------|--------|---------|
| `GET /api/geocode/zip?zip=10001` | Offline ZIP table | never |
| `GET /api/geocode/reverse` within 25 km of a US ZIP centroid | Offline ZIP table (nearest centroid) | never |
| `GET /api/geocode/reverse` elsewhere | Nominatim `/reverse` | fallback |
| Location create/update, US ZIP (`country` blank, USA/US/United States or a US territory) | Offline ZIP table | never |
| Location create/update, non-US or non-ZIP postcode | Nominatim `/search?q=<city, state, postcode, country>` | fallback |
| `scripts/geocode_existing_locations.py` | Offline ZIP table | never |

Location geocoding never sends the street address: results stay at ZIP/city
precision, as before, and a breeder's street does not leave the server.
Reverse lookups near a land border (Windsor, Tijuana, ...) can return the
nearest US ZIP rather than the foreign city; that is acceptable for a US-only
breeder search and is what the 25 km cut-off trades for staying offline.

Map search (`/api/search/*`) and search alerts take latitude/longitude from the
client (which got them from `/api/geocode/zip`) and never geocode themselves.

## Offline ZIP table

- Data: `app/data/us_zip_codes.csv.gz` (~41k ZIPs: 50 states, DC, PR, VI, GU, AS, MP).
- Source and license: GeoNames postal codes, CC BY 4.0. See `app/data/README.md`
  for attribution and refresh steps (`scripts/build_us_zip_table.py`).
- Code: `app/services/zip_table.py` (pure, no I/O besides reading the file).
  Parsed once on first use (~0.5 s, run in a worker thread) and kept in memory
  (~17 MB). Exact lookup is a dict; reverse lookup uses a 1°×1° grid index.
- Accepts `12345` and `12345-6789` (only the first five digits are looked up).
- Why a bundled file rather than a DB table via Alembic: the data is static,
  read-only reference data that ships with the code; a file needs no migration
  (the hotfix to master stays independent of develop's migration chain), no
  seed step, no DB round trip, and tests use it without PostGIS.

### Responses

| Case | Status | Body |
|------|--------|------|
| Known ZIP | 200 | `{"latitude": 40.7484, "longitude": -73.9967}` |
| ZIP+4 (`10001-1234`) | 200 | same as `10001` |
| Malformed ZIP | 422 | `{"detail": [...], "error_code": "VALIDATION_ERROR"}` |
| ZIP not in table | 404 | `{"detail": "ZIP code 00000 not found", "error_code": "NOT_FOUND"}` |

Unknown 5-digit ZIPs are **not** sent to Nominatim: the table covers every
USPS ZIP GeoNames knows, so a miss is almost always a typo, and forwarding typos
is exactly the traffic that gets an IP blocked.

## Nominatim fallback

All calls go through `NominatimClient`:

- **User-Agent:** `NOMINATIM_USER_AGENT`, default `Breedly/1.0 (+https://breedly.us)`.
- **Rate limit:** `GEOCODING_RATE_LIMIT` (≤ 1.0) requests per second for the whole
  deployment: each uvicorn worker takes `1/WEB_CONCURRENCY` of it (module-level
  guard, since the service is built per request). A request that would wait more
  than 2 s for a slot gets a 503 instead of queueing.
- **Cache:** Redis, `GEOCODING_CACHE_TTL` (24 h), keys `geocode:reverse:<lat>:<lon>`
  (4 decimals) and `geocode:address:<query>` (query capped at 200 chars). Empty
  results are cached too. httpx request logging is raised to WARNING so query
  strings (coordinates, addresses) are not logged.
- **Timeout:** `NOMINATIM_TIMEOUT_SECONDS` (3 s).
- **Cooldown:** after a refusal (403/429/629/5xx), timeout, network error or
  non-JSON body, Nominatim is skipped for `NOMINATIM_COOLDOWN_SECONDS` (300 s), per
  worker. Other 4xx reject one query only: no cooldown, treated as "no result"
  (reverse geocoding then answers 404, as it does for `{"error": "Unable to geocode"}`).
- **Errors:** always `503 {"detail": "Location lookup is temporarily unavailable...",
  "error_code": "HTTP_503"}` with `Retry-After`. Never 502/504: Cloudflare swaps
  those for its own page, which has no CORS headers. Location create/update never
  fail because of geocoding; the location is saved without new coordinates.

CORS headers are present on these 4xx/5xx responses because `CORSMiddleware` is
the outermost middleware (see `tests/integration/test_geocoding_api.py`).

## Tests

```bash
pytest --no-cov tests/unit/test_zip_table.py tests/unit/test_geocoding_service.py \
  tests/unit/test_location_geocoding.py tests/integration/test_geocoding_api.py
```

None of them need the network, Redis or PostGIS.
