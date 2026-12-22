"""
Pure, DB-free rules for saved search alerts: limits, digest throttling,
unsubscribe tokens, human-readable criteria and frontend links.
"""
import base64
import hashlib
import hmac
import uuid
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlencode

MAX_ACTIVE_ALERTS_PER_USER = 10
# Each alert emails at most one digest per this interval.
DIGEST_INTERVAL = timedelta(days=1)
# Offspring shown in one digest; the rest stay undelivered and lead the next digest.
MAX_PETS_PER_EMAIL = 6

_KIND_LABELS = {"dog": "Dogs", "cat": "Cats"}
_TOKEN_PURPOSE = b"search-alert-unsubscribe:"


def digest_due(last_notified_at: Optional[datetime], now: datetime) -> bool:
    """True if the alert may send a digest now."""
    return last_notified_at is None or last_notified_at <= now - DIGEST_INTERVAL


def digest_cutoff(now: datetime) -> datetime:
    """Alerts last notified at or before this moment are due."""
    return now - DIGEST_INTERVAL


# ── unsubscribe tokens ─────────────────────────────────────────────

def _signature(secret_key: str, alert_id: uuid.UUID) -> str:
    mac = hmac.new(secret_key.encode(), _TOKEN_PURPOSE + str(alert_id).encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:18]).decode().rstrip("=")


def make_unsubscribe_token(secret_key: str, alert_id: uuid.UUID) -> str:
    """Signed, non-expiring token that cancels one alert without logging in."""
    return f"{alert_id}.{_signature(secret_key, alert_id)}"


def read_unsubscribe_token(secret_key: str, token: str) -> Optional[uuid.UUID]:
    """The alert id a valid token names, else None."""
    alert_part, _, sig = (token or "").partition(".")
    try:
        alert_id = uuid.UUID(alert_part)
    except ValueError:
        return None
    if not hmac.compare_digest(_signature(secret_key, alert_id), sig):
        return None
    return alert_id


# ── criteria in words / links ──────────────────────────────────────

def describe_criteria(
    *, animal_kind: Optional[str], breed_name: Optional[str], breed_kind: Optional[str],
    radius_miles: int, zip_code: Optional[str], location_label: Optional[str],
) -> str:
    """e.g. 'Dogs: Golden Retriever — within 60 miles of ZIP 21704'."""
    kind = _KIND_LABELS.get(animal_kind or breed_kind or "", "All pets")
    what = f"{kind}: {breed_name}" if breed_name else kind
    if zip_code:
        where = f"ZIP {zip_code}"
    elif location_label:
        where = location_label
    else:
        where = "your search area"
    return f"{what} — within {radius_miles} miles of {where}"


def search_url(
    frontend_url: str, *, zip_code: Optional[str], radius_miles: int,
    animal_kind: Optional[str], breed_id: Optional[int],
) -> str:
    """The pet search with the alert's criteria (offspring view)."""
    params: dict = {"view": "offspring", "radius": radius_miles}
    if zip_code:
        params["zip"] = zip_code
    if animal_kind:
        params["kind"] = animal_kind
    if breed_id:
        params["breed_id"] = breed_id
    return f"{frontend_url.rstrip('/')}/search-pets?{urlencode(params)}"


def unsubscribe_page_url(frontend_url: str, token: str) -> str:
    return f"{frontend_url.rstrip('/')}/search-alerts/unsubscribe?{urlencode({'token': token})}"


def offspring_url(frontend_url: str, offspring_id: uuid.UUID) -> str:
    return f"{frontend_url.rstrip('/')}/offspring/{offspring_id}"


def absolute_url(url: Optional[str], public_api_url: str) -> Optional[str]:
    """Make a storage URL absolute for email clients; None if it can't be."""
    if not url:
        return None
    if url.startswith(("http://", "https://")):
        return url
    if not public_api_url:
        return None
    return f"{public_api_url.rstrip('/')}/{url.lstrip('/')}"
