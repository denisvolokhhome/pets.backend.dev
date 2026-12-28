# Environment Variables Documentation

## Overview

This document describes all environment variables used by the Pet Breeding API, including the Pet Search with Map feature. All variables should be defined in a `.env` file in the project root.

## Quick Start

```bash
# Copy the example file
cp .env.example .env

# Edit with your values
nano .env
```

---

## Required Variables

These variables MUST be set for the application to function.

### Database Configuration

#### `DATABASE_URL`

PostgreSQL database connection string with asyncpg driver.

**Format:** `postgresql+asyncpg://user:password@host:port/database`

**Example:**
```bash
DATABASE_URL=postgresql+asyncpg://postgres:mypassword@localhost:5432/pet_breeding_db
```

**Notes:**
- Must use `postgresql+asyncpg://` driver for async support
- Ensure PostgreSQL 12+ is installed
- Database must exist before starting application
- User must have CREATE EXTENSION privileges for PostGIS

**Validation:**
```bash
# Test connection
poetry run python -c "from app.database import engine; import asyncio; asyncio.run(engine.connect())"
```

---

### Authentication Configuration

#### `SECRET_KEY`

Secret key for JWT token generation and encryption.

**Format:** String (minimum 32 characters)

**Example:**
```bash
SECRET_KEY=your-secret-key-here-change-in-production
```

**Generation:**
```bash
# Generate a secure random key
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

**Notes:**
- MUST be changed from default in production
- Keep this value secret and secure
- Changing this will invalidate all existing JWT tokens
- Use different keys for development and production

**Security:**
- Minimum 32 characters
- Use cryptographically secure random generation
- Store securely (environment variables, secrets manager)
- Never commit to version control

---

#### `JWT_LIFETIME_SECONDS`

JWT token lifetime in seconds.

**Format:** Integer

**Default:** `3600` (1 hour)

**Example:**
```bash
JWT_LIFETIME_SECONDS=3600
```

**Recommendations:**
- Development: 3600 (1 hour)
- Production: 1800-3600 (30 minutes to 1 hour)
- Mobile apps: 7200-86400 (2 hours to 1 day)

---

### Redis Configuration

#### `REDIS_URL`

Redis connection URL for caching.

**Format:** `redis://[password@]host:port/database`

**Examples:**
```bash
# Without password
REDIS_URL=redis://localhost:6379/0

# With password
REDIS_URL=redis://:mypassword@localhost:6379/0

# Remote Redis
REDIS_URL=redis://:password@redis.example.com:6379/0
```

**Notes:**
- Required for geocoding cache
- Database 0 is recommended for this application
- Ensure Redis 6.0+ is installed and running

**Validation:**
```bash
# Test connection
redis-cli -u redis://localhost:6379/0 ping
# Should return: PONG

# Or with Python
poetry run python -c "import redis; r = redis.from_url('redis://localhost:6379/0'); print(r.ping())"
```

---

### Application Configuration

#### `ALLOWED_ORIGINS`

Comma-separated list of allowed CORS origins.

**Format:** Comma-separated URLs

**Example:**
```bash
# Development
ALLOWED_ORIGINS=http://localhost:3000,http://localhost:4200

# Production
ALLOWED_ORIGINS=https://app.example.com,https://www.example.com
```

**Notes:**
- Required for frontend to access API
- Include all frontend URLs (with protocol and port)
- Do not use wildcards (*) in production
- Include both www and non-www versions if applicable

---

## Geocoding Configuration

These variables configure the geocoding service for the Pet Search with Map feature.

US ZIP codes are resolved offline from `app/data/us_zip_codes.csv.gz` and need no
configuration. Nominatim is only a fallback (reverse geocoding outside the US,
non-US location addresses); the variables below apply to that fallback.

### `NOMINATIM_URL`

Base URL for Nominatim geocoding service.

**Format:** URL

**Default:** `https://nominatim.openstreetmap.org`

**Example:**
```bash
# Public Nominatim
NOMINATIM_URL=https://nominatim.openstreetmap.org

# Local Nominatim instance
NOMINATIM_URL=http://localhost:8080

# Alternative service (Photon)
NOMINATIM_URL=https://photon.komoot.io
```

**Notes:**
- Public Nominatim is free but rate-limited
- Consider running local instance for high volume
- See [Geocoding Service Documentation](GEOCODING_SERVICE.md) for alternatives

---

### `NOMINATIM_USER_AGENT`

User-Agent header for Nominatim requests. Replaces `GEOCODING_USER_AGENT`, which
is no longer read.

**Default:** `Breedly/1.0 (+https://breedly.us)`

**Notes:**
- REQUIRED by the [Nominatim usage policy](https://operations.osmfoundation.org/policies/nominatim/):
  it must identify the application and give a way to contact it. Use the site URL,
  not a personal email address.
- A bare `App/1.0` without contact is what got the home IP blocked (HTTP 629) on 2026-12-22.

---

### `NOMINATIM_TIMEOUT_SECONDS`

Timeout for one Nominatim request. **Default:** `3.0` (0.5–10).

---

### `NOMINATIM_COOLDOWN_SECONDS`

After Nominatim refuses a request (403/429/629/5xx) or fails (timeout, network),
skip it for this many seconds and answer 503 with `Retry-After` straight away.
**Default:** `300` (0–3600).

---

### `GEOCODING_RATE_LIMIT`

Maximum requests per second to Nominatim.

**Format:** Float

**Default:** `1.0`

**Example:**
```bash
GEOCODING_RATE_LIMIT=1.0
```

**Notes:**
- Capped at 1.0 (Nominatim usage policy: "absolute maximum of 1 request per second")
- Shared by all uvicorn workers (each gets `1/WEB_CONCURRENCY`); requests that would wait more than 2 s for a slot get a 503
- Violations may result in IP blocking

---

### `GEOCODING_CACHE_TTL`

Cache time-to-live for geocoding results in seconds.

**Format:** Integer

**Default:** `86400` (24 hours)

**Example:**
```bash
GEOCODING_CACHE_TTL=86400
```

**Recommendations:**
- Development: 3600 (1 hour)
- Production: 86400-259200 (1-3 days)
- Addresses rarely change, longer TTL is safe

**Notes:**
- Longer TTL reduces external API calls
- Improves response time and reliability
- Reduces load on Nominatim
- ZIP codes and addresses are stable data

---

## Optional Variables

These variables have sensible defaults but can be customized.

### Storage Configuration

#### `STORAGE_PATH`

Directory path for uploaded files.

**Format:** Relative or absolute path

**Default:** `storage/app`

**Example:**
```bash
# Relative path
STORAGE_PATH=storage/app

# Absolute path
STORAGE_PATH=/var/www/pet-breeding/storage
```

**Notes:**
- Uploads now live in object storage (see below). This directory only holds
  copies from before the move; they are copied into RustFS at startup, and
  documents are deleted from it once moved.

---

#### Object storage (`S3_*`, `OBJECT_STORAGE`)

Uploads are stored in RustFS (S3-compatible): images in the `photos` bucket
(served by the backend at the existing `/storage/...` URLs), documents in the
private `documents` bucket (served only through 15-minute signed links).
The backend creates both buckets at startup, and `/health` returns 503 when
storage is unreachable.

| Variable | Default | Notes |
|---|---|---|
| `S3_ENDPOINT_URL` | `http://localhost:9000` | `http://rustfs:9000` in the deployed stacks |
| `S3_ACCESS_KEY` | (empty) | Same value as RustFS `RUSTFS_ACCESS_KEY`; secret, set in the server `.env` |
| `S3_SECRET_KEY` | (empty) | Same value as RustFS `RUSTFS_SECRET_KEY`; secret, set in the server `.env` |
| `S3_REGION` | `us-east-1` | Any value works with RustFS |
| `S3_PHOTOS_BUCKET` | `photos` | |
| `S3_DOCUMENTS_BUCKET` | `documents` | |
| `OBJECT_STORAGE` | `s3` | `memory` is for the test suite only |

---

#### `STORAGE_URL`

Public URL path for accessing stored files.

**Format:** URL path

**Default:** `/storage`

**Example:**
```bash
STORAGE_URL=/storage
```

**Notes:**
- Used to generate public URLs for images
- Should match web server configuration
- Typically served via symlink or reverse proxy

---

### Application Configuration

#### `APP_NAME`

Application name for display and logging.

**Format:** String

**Default:** `Pet Breeding API`

**Example:**
```bash
APP_NAME=Pet Breeding API
```

---

#### `DEBUG`

Enable debug mode.

**Format:** Boolean (`True` or `False`)

**Default:** `False`

**Example:**
```bash
# Development
DEBUG=True

# Production
DEBUG=False
```

**Notes:**
- MUST be `False` in production
- Enables detailed error messages
- Enables auto-reload in development
- Exposes sensitive information when `True`

---

#### `ENVIRONMENT`

Deployment environment: `development`, `staging` or `production`.

**Default:** `development`

**Notes:**
- `production` validates sign-up emails with the same strict rules as forgot-password
  (pydantic `EmailStr`), rejecting reserved/special-use domains such as `.test`, `.local`
  and `.invalid`, so every account that can register can also reset its password.
- Any other value keeps sign-up permissive and lets `EmailStr` accept `.test` domains, so
  QA accounts like `tester@example.test` work end-to-end (including password reset).
- `production` also turns the API docs off, see `ENABLE_API_DOCS`.

---

#### `ENABLE_API_DOCS`

Serves `/api/docs`, `/api/redoc` and `/api/openapi.json`. When off, all of them answer 404.

**Format:** Boolean (`true` or `false`)

**Default:** unset or empty, which means off when `ENVIRONMENT=production` and on otherwise.
`docker-compose.prod.yml` also sets it to `false`, so the server's `.env` cannot turn it on.

---

#### `CLIENT_IP_HEADER` / `TRUSTED_PROXY_HOPS`

How the real client IP is determined for rate limiting (sign-in, registration, messaging,
billing). The leftmost `X-Forwarded-For` entry is written by the client and is never trusted.

**Defaults:** `CLIENT_IP_HEADER=` (unused), `TRUSTED_PROXY_HOPS=1`

**Example (Cloudflare Tunnel → nginx → backend):**
```bash
CLIENT_IP_HEADER=CF-Connecting-IP
```

**Notes:**
- When `CLIENT_IP_HEADER` is set and present on the request, its value is used. Only use a
  header your edge always overwrites (Cloudflare does for `CF-Connecting-IP`), and make sure
  the backend port is not reachable directly from the internet.
- Otherwise the client IP is the entry `TRUSTED_PROXY_HOPS` positions from the right of
  `X-Forwarded-For` (each proxy appends the address it saw). `0` ignores the header and uses
  the socket peer.
- Misconfiguration symptom: every user shares one IP (the proxy's), so limits such as
  "3 registrations per 10 minutes" apply site-wide. Check the `client` field in request logs.

---

### Feature Flags

#### `ENABLE_SERVICE_PROVIDERS`

Enables the service provider account type (registration, service listings/CRUD,
and the public service search + provider profile endpoints).

**Format:** Boolean (`True` or `False`)

**Default:** `False`

**Example:**
```bash
ENABLE_SERVICE_PROVIDERS=False
```

**Notes:**
- Pre-launch, this stays `False` so the entire service-provider surface is hidden.
- While disabled: `/api/auth/register/service-provider` returns 404, the whole
  `/api/services/*` router (including the public `/search` and
  `/provider/{user_id}/public` endpoints) returns 404, and existing
  service-provider accounts are locked out of provider-only actions (including
  the shared location-creation endpoint's service-provider branch).
- Must match `enableServiceProviders` in `pets.frontend.dev`'s
  `src/environments/environment*.ts` — keep both flags in sync so the UI and
  API agree on whether the feature is live.

---

#### `ENABLE_WAITLIST`

Enables breeder waitlists and manually tracked deposits (the `/api/waitlist/*`
routes and waitlist notifications).

**Format:** Boolean (`True` or `False`)

**Default:** `False`

**Example:**
```bash
ENABLE_WAITLIST=false
```

**Notes:**
- While disabled, every waitlist route returns 404. The tables always exist
  (created by the migration), so enabling later needs no migration.
- Must match `enableWaitlist` in `pets.frontend.dev`'s
  `src/environments/environment*.ts` — keep both flags in sync.

---

#### `ENABLE_TURNSTILE` / `TURNSTILE_SECRET_KEY`

Cloudflare Turnstile captcha on anonymous auth forms: every register variant
(`/api/auth/register`, `/register/pet-seeker`, `/register/service-provider`,
`/register/from-message`), `/api/auth/jwt/login`, `/api/auth/forgot-password`
and `/api/auth/reset-password`.

**Format:** Boolean / string

**Default:** `False` / empty

**Example (dev, Cloudflare's public always-pass test secret):**
```bash
ENABLE_TURNSTILE=true
TURNSTILE_SECRET_KEY=1x0000000000000000000000000000000AA
```

**Notes:**
- The frontend sends the widget token in the `X-Turnstile-Token` request header.
  The backend checks it with `https://challenges.cloudflare.com/turnstile/v0/siteverify`
  (`secret`, `response`, `remoteip` = the resolved client IP).
- When on, a missing/invalid token, an empty secret, or Cloudflare being
  unreachable (5 s timeout) returns 400 `{"detail": "captcha_failed"}`.
- Must match `enableTurnstile` / `turnstileSiteKey` in `pets.frontend.dev`'s
  `src/environments/environment*.ts`. Dev compose defaults it on with the test
  secret; prod compose defaults it off.

### Contact Support

#### `SUPPORT_EMAIL`

- **Default:** `support@breedly.us`
- Address that receives Contact support requests.

#### `SUPPORT_AGENT_EMAILS`

- **Default:** empty
- Comma-separated emails of the accounts that answer support requests in Messages as
  "Breedly Support". Only accounts with a verified email count. See
  [api-contract-support.md](api-contract-support.md).

### Metrics

#### `METRICS_TOKEN` / `PROMETHEUS_MULTIPROC_DIR`

`METRICS_TOKEN` is the bearer token for `GET /metrics`; empty (the default) means the endpoint
answers 404. `PROMETHEUS_MULTIPROC_DIR` is an existing directory, empty at start, where several
workers share their numbers; `docker-compose.prod.yml` sets it. See [metrics.md](metrics.md).

---

### Server Configuration

#### `HOST`

Server bind address.

**Format:** IP address

**Default:** `0.0.0.0`

**Example:**
```bash
# Listen on all interfaces
HOST=0.0.0.0

# Listen on localhost only
HOST=127.0.0.1
```

---

#### `PORT`

Server port number.

**Format:** Integer

**Default:** `8000`

**Example:**
```bash
PORT=8000
```

---

### Image Upload Configuration

#### `MAX_IMAGE_SIZE_MB`

Maximum image upload size in megabytes.

**Format:** Integer

**Default:** `10`

**Example:**
```bash
MAX_IMAGE_SIZE_MB=10
```

---

#### `ALLOWED_IMAGE_TYPES`

Comma-separated list of allowed image MIME types.

**Format:** Comma-separated MIME types

**Default:** `image/jpeg,image/png,image/webp`

**Example:**
```bash
ALLOWED_IMAGE_TYPES=image/jpeg,image/png,image/webp
```

---

#### `IMAGE_MAX_WIDTH`

Maximum image width in pixels.

**Format:** Integer

**Default:** `1920`

**Example:**
```bash
IMAGE_MAX_WIDTH=1920
```

---

#### `IMAGE_MAX_HEIGHT`

Maximum image height in pixels.

**Format:** Integer

**Default:** `1920`

**Example:**
```bash
IMAGE_MAX_HEIGHT=1920
```

---

#### `IMAGE_QUALITY`

JPEG compression quality (1-100).

**Format:** Integer (1-100)

**Default:** `85`

**Example:**
```bash
IMAGE_QUALITY=85
```

**Recommendations:**
- High quality: 90-95
- Balanced: 80-85
- Smaller files: 70-75

---

### Breeding Planner Reminders

#### `PLANNER_REMINDERS_ENABLED`

Runs the in-process sweep that sends breeding milestone reminders (in-app notification + email). Never runs when `TESTING=1`. Each milestone is claimed atomically, so running several workers is safe.

**Format:** Boolean

**Default:** `true`

**Example:**
```bash
PLANNER_REMINDERS_ENABLED=true
```

---

#### `PLANNER_REMINDER_INTERVAL_SECONDS`

Seconds between reminder sweeps. Reminders are day-granular, so the default is plenty.

**Format:** Integer (≥ 60)

**Default:** `3600`

**Example:**
```bash
PLANNER_REMINDER_INTERVAL_SECONDS=3600
```

---

## Environment-Specific Examples

### Development Environment

```bash
# Database
DATABASE_URL=postgresql+asyncpg://postgres:password@localhost:5432/pet_breeding_dev

# Authentication
SECRET_KEY=dev-secret-key-change-in-production
JWT_LIFETIME_SECONDS=3600

# Storage
STORAGE_PATH=storage/app
STORAGE_URL=/storage
S3_ENDPOINT_URL=http://localhost:9000
S3_ACCESS_KEY=breedly-dev
S3_SECRET_KEY=breedly-dev-secret

# Application
APP_NAME=Pet Breeding API (Dev)
DEBUG=True
ALLOWED_ORIGINS=http://localhost:3000,http://localhost:4200

# Server
HOST=0.0.0.0
PORT=8000

# Redis
REDIS_URL=redis://localhost:6379/0

# Geocoding
NOMINATIM_URL=https://nominatim.openstreetmap.org
NOMINATIM_USER_AGENT=Breedly/1.0-dev (+https://breedly.us)
GEOCODING_RATE_LIMIT=1.0
GEOCODING_CACHE_TTL=3600

# Images
MAX_IMAGE_SIZE_MB=10
ALLOWED_IMAGE_TYPES=image/jpeg,image/png,image/webp
IMAGE_MAX_WIDTH=1920
IMAGE_MAX_HEIGHT=1920
IMAGE_QUALITY=85
```

### Production Environment

```bash
# Database
DATABASE_URL=postgresql+asyncpg://prod_user:secure_password@db.example.com:5432/pet_breeding_prod

# Authentication
SECRET_KEY=<generate-secure-random-key-32-chars-minimum>
JWT_LIFETIME_SECONDS=3600

# Storage
STORAGE_PATH=/var/www/pet-breeding/storage
STORAGE_URL=/storage

# Application
APP_NAME=Pet Breeding API
DEBUG=False
ALLOWED_ORIGINS=https://app.example.com,https://www.example.com

# Server
HOST=0.0.0.0
PORT=8000

# Redis
REDIS_URL=redis://:secure_password@redis.example.com:6379/0

# Geocoding
NOMINATIM_URL=https://nominatim.openstreetmap.org
NOMINATIM_USER_AGENT=Breedly/1.0 (+https://breedly.us)
GEOCODING_RATE_LIMIT=1.0
GEOCODING_CACHE_TTL=86400

# Images
MAX_IMAGE_SIZE_MB=10
ALLOWED_IMAGE_TYPES=image/jpeg,image/png,image/webp
IMAGE_MAX_WIDTH=1920
IMAGE_MAX_HEIGHT=1920
IMAGE_QUALITY=85
```

### Testing Environment

```bash
# Database
DATABASE_URL=postgresql+asyncpg://test:test@localhost:5432/test_db

# Authentication
SECRET_KEY=test-secret-key
JWT_LIFETIME_SECONDS=3600

# Storage
STORAGE_PATH=storage/test
STORAGE_URL=/storage

# Application
APP_NAME=Pet Breeding API (Test)
DEBUG=True
ALLOWED_ORIGINS=*

# Server
HOST=0.0.0.0
PORT=8000

# Redis
REDIS_URL=redis://localhost:6379/1

# Geocoding
NOMINATIM_URL=https://nominatim.openstreetmap.org
NOMINATIM_USER_AGENT=Breedly/1.0-test (+https://breedly.us)
GEOCODING_RATE_LIMIT=1.0
GEOCODING_CACHE_TTL=60

# Images
MAX_IMAGE_SIZE_MB=5
ALLOWED_IMAGE_TYPES=image/jpeg,image/png
IMAGE_MAX_WIDTH=1024
IMAGE_MAX_HEIGHT=1024
IMAGE_QUALITY=75
```

---

## Validation

### Check All Variables

```bash
# Load and display configuration
poetry run python -c "from app.config import settings; import json; print(json.dumps(settings.model_dump(), indent=2, default=str))"
```

### Test Database Connection

```bash
poetry run python -c "from app.database import engine; import asyncio; asyncio.run(engine.connect()); print('Database OK')"
```

### Test Redis Connection

```bash
poetry run python -c "import redis; r = redis.from_url('redis://localhost:6379/0'); r.ping(); print('Redis OK')"
```

### Test Geocoding

```bash
# Start application
poetry run uvicorn app.main:app --reload

# Test geocoding endpoint
curl "http://localhost:8000/api/geocode/zip?zip=10001"
```

---

## Security Best Practices

1. **Never commit `.env` files** to version control
   ```bash
   # Add to .gitignore
   echo ".env" >> .gitignore
   ```

2. **Use different keys** for each environment
   - Development: Simple key for convenience
   - Staging: Secure key, different from production
   - Production: Highly secure, rotated regularly

3. **Rotate secrets regularly**
   - Change `SECRET_KEY` every 90 days
   - Update Redis password quarterly
   - Rotate database credentials annually

4. **Use secrets management** in production
   - AWS Secrets Manager
   - HashiCorp Vault
   - Azure Key Vault
   - Environment variables in container orchestration

5. **Restrict access** to `.env` files
   ```bash
   chmod 600 .env
   ```

6. **Validate configuration** on startup
   - Application validates all required variables
   - Fails fast with clear error messages
   - Logs configuration issues (without exposing secrets)

---

## Troubleshooting

### Missing Required Variable

**Error:**
```
ValidationError: 1 validation error for Settings
DATABASE_URL
  field required (type=value_error.missing)
```

**Solution:**
- Add the missing variable to `.env`
- Ensure `.env` file is in the correct location
- Check for typos in variable names

### Invalid Database URL

**Error:**
```
sqlalchemy.exc.ArgumentError: Could not parse SQLAlchemy URL from string
```

**Solution:**
- Verify URL format: `postgresql+asyncpg://user:pass@host:port/db`
- Check for special characters in password (URL encode if needed)
- Ensure asyncpg driver is specified

### Redis Connection Failed

**Error:**
```
redis.exceptions.ConnectionError: Error connecting to Redis
```

**Solution:**
- Verify Redis is running: `redis-cli ping`
- Check `REDIS_URL` format
- Verify host and port are correct
- Check firewall rules

### Geocoding Rate Limit

**Error:**
```
HTTPException: 429 Too Many Requests
```

**Solution:**
- Verify Redis caching is working
- Check cache hit rate: `redis-cli keys "geocode:*"`
- Ensure `GEOCODING_RATE_LIMIT` is 1.0 or less
- Consider local Nominatim instance for high volume

---

## Related Documentation

- [Main README](../README.md)
- [Pet Search Map API Documentation](PET_SEARCH_MAP_API.md)
- [Geocoding Service Documentation](GEOCODING_SERVICE.md)
- [Deployment Checklist](DEPLOYMENT_CHECKLIST.md)
