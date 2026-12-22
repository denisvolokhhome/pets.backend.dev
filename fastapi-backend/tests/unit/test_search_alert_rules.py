"""Pure rules for saved search alerts."""
import uuid
from datetime import datetime, timedelta, timezone

from app.services import search_alert_rules as rules

KEY = "k" * 40
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def test_digest_due_at_most_once_a_day():
    assert rules.digest_due(None, NOW)
    assert rules.digest_due(NOW - timedelta(days=1), NOW)
    assert not rules.digest_due(NOW - timedelta(hours=23), NOW)


def test_unsubscribe_token_round_trip():
    alert_id = uuid.uuid4()
    token = rules.make_unsubscribe_token(KEY, alert_id)
    assert rules.read_unsubscribe_token(KEY, token) == alert_id


def test_unsubscribe_token_rejects_tampering():
    alert_id, other = uuid.uuid4(), uuid.uuid4()
    token = rules.make_unsubscribe_token(KEY, alert_id)
    sig = token.split(".", 1)[1]
    assert rules.read_unsubscribe_token(KEY, f"{other}.{sig}") is None
    assert rules.read_unsubscribe_token("x" * 40, token) is None
    assert rules.read_unsubscribe_token(KEY, "garbage") is None
    assert rules.read_unsubscribe_token(KEY, "") is None


def test_describe_criteria():
    assert rules.describe_criteria(
        animal_kind="dog", breed_name="Golden Retriever", breed_kind="dog",
        radius_miles=60, zip_code="21704", location_label=None,
    ) == "Dogs: Golden Retriever — within 60 miles of ZIP 21704"
    # kind falls back to the breed's
    assert rules.describe_criteria(
        animal_kind=None, breed_name="Persian", breed_kind="cat",
        radius_miles=20, zip_code=None, location_label="Austin, TX",
    ) == "Cats: Persian — within 20 miles of Austin, TX"
    assert rules.describe_criteria(
        animal_kind=None, breed_name=None, breed_kind=None,
        radius_miles=40, zip_code=None, location_label=None,
    ) == "All pets — within 40 miles of your search area"


def test_links():
    url = rules.search_url("https://breedly.us/", zip_code="20850", radius_miles=60, animal_kind="dog", breed_id=7)
    assert url == "https://breedly.us/search-pets?view=offspring&radius=60&zip=20850&kind=dog&breed_id=7"
    assert rules.unsubscribe_page_url("https://breedly.us", "a.b") == \
        "https://breedly.us/search-alerts/unsubscribe?token=a.b"


def test_absolute_url():
    assert rules.absolute_url("/storage/a.jpg", "https://api.breedly.us/") == "https://api.breedly.us/storage/a.jpg"
    assert rules.absolute_url("https://cdn/x.jpg", "") == "https://cdn/x.jpg"
    assert rules.absolute_url("/storage/a.jpg", "") is None
    assert rules.absolute_url(None, "https://api") is None
