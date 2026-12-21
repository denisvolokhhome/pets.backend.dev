"""Saved search alerts: HTTP surface, roles, limits, token unsubscribe and the feature flag."""
import uuid

import pytest

from app.models.search_alert import SearchAlert
from app.services import search_alert_rules as rules

BODY = {"latitude": 39.14, "longitude": -77.2, "radius": 60, "zip_code": "20850", "animal_kind": "dog"}


async def _auth(client, user):
    r = await client.post("/api/auth/jwt/login", data={"username": user.email, "password": "testpass123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture
async def seeker(async_session, test_pet_seeker):
    test_pet_seeker.account_type = "pet_seeker"
    await async_session.commit()
    return test_pet_seeker


@pytest.mark.asyncio
async def test_create_list_delete(unauthenticated_client, seeker, test_breed):
    h = await _auth(unauthenticated_client, seeker)
    r = await unauthenticated_client.post("/api/search-alerts", json={**BODY, "breed_id": test_breed.id}, headers=h)
    assert r.status_code == 201, r.text
    alert = r.json()
    assert alert["radius"] == 60 and alert["zip_code"] == "20850" and alert["breed_name"] == "Test Breed"
    assert alert["description"] == "Dogs: Test Breed — within 60 miles of ZIP 20850"
    assert alert["is_active"] is True and alert["last_notified_at"] is None

    r = await unauthenticated_client.get("/api/search-alerts", headers=h)
    assert r.status_code == 200
    assert [a["id"] for a in r.json()["alerts"]] == [alert["id"]]
    assert r.json()["limit"] == rules.MAX_ACTIVE_ALERTS_PER_USER

    r = await unauthenticated_client.delete(f"/api/search-alerts/{alert['id']}", headers=h)
    assert r.status_code == 204
    r = await unauthenticated_client.get("/api/search-alerts", headers=h)
    assert r.json()["alerts"] == []


@pytest.mark.asyncio
async def test_same_search_twice_returns_existing(unauthenticated_client, seeker):
    h = await _auth(unauthenticated_client, seeker)
    first = await unauthenticated_client.post("/api/search-alerts", json=BODY, headers=h)
    again = await unauthenticated_client.post("/api/search-alerts", json=BODY, headers=h)
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["id"] == first.json()["id"]


@pytest.mark.asyncio
async def test_limit_per_user(unauthenticated_client, seeker):
    h = await _auth(unauthenticated_client, seeker)
    for radius in range(1, rules.MAX_ACTIVE_ALERTS_PER_USER + 1):
        r = await unauthenticated_client.post("/api/search-alerts", json={**BODY, "radius": radius}, headers=h)
        assert r.status_code == 201, r.text
    r = await unauthenticated_client.post("/api/search-alerts", json={**BODY, "radius": 99}, headers=h)
    assert r.status_code == 409
    assert r.json() == {"detail": "SEARCH_ALERT_LIMIT_REACHED", "error_code": "HTTP_409"}


@pytest.mark.asyncio
async def test_only_pet_seekers(unauthenticated_client, test_breeder):
    r = await unauthenticated_client.post("/api/search-alerts", json=BODY)
    assert r.status_code == 401
    h = await _auth(unauthenticated_client, test_breeder)
    r = await unauthenticated_client.post("/api/search-alerts", json=BODY, headers=h)
    assert r.status_code == 403
    assert r.json()["detail"] == "PET_SEEKER_REQUIRED"
    r = await unauthenticated_client.get("/api/search-alerts", headers=h)
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_validation(unauthenticated_client, seeker, test_breed):
    h = await _auth(unauthenticated_client, seeker)
    for bad in ({**BODY, "radius": 0}, {**BODY, "radius": 101}, {**BODY, "zip_code": "2085"},
                {**BODY, "animal_kind": "horse"}, {**BODY, "breed_id": 999999},
                {**BODY, "animal_kind": "cat", "breed_id": test_breed.id}):
        r = await unauthenticated_client.post("/api/search-alerts", json=bad, headers=h)
        assert r.status_code == 422, (bad, r.text)


@pytest.mark.asyncio
async def test_cannot_delete_someone_elses_alert(unauthenticated_client, async_session, seeker, test_breeder):
    other = SearchAlert(user_id=test_breeder.id, latitude=1, longitude=1, radius_miles=10)
    async_session.add(other)
    await async_session.commit()
    h = await _auth(unauthenticated_client, seeker)
    r = await unauthenticated_client.delete(f"/api/search-alerts/{other.id}", headers=h)
    assert r.status_code == 404
    r = await unauthenticated_client.delete(f"/api/search-alerts/{uuid.uuid4()}", headers=h)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_unsubscribe_by_token_without_login(unauthenticated_client, async_session, seeker):
    from app.services.search_alert_service import settings
    alert = SearchAlert(user_id=seeker.id, latitude=1, longitude=1, radius_miles=10, zip_code="20850")
    async_session.add(alert)
    await async_session.commit()
    token = rules.make_unsubscribe_token(settings.secret_key, alert.id)

    for _ in range(2):  # idempotent
        r = await unauthenticated_client.post("/api/search-alerts/unsubscribe", params={"token": token})
        assert r.status_code == 200, r.text
        assert r.json() == {"unsubscribed": True, "description": "All pets — within 10 miles of ZIP 20850"}
    await async_session.refresh(alert)
    assert alert.is_active is False and alert.unsubscribed_at is not None

    h = await _auth(unauthenticated_client, seeker)
    assert (await unauthenticated_client.get("/api/search-alerts", headers=h)).json()["alerts"] == []
    # a cancelled alert no longer counts as a duplicate
    r = await unauthenticated_client.post(
        "/api/search-alerts", json={"latitude": 1, "longitude": 1, "radius": 10}, headers=h)
    assert r.status_code == 201

    bad = token[:-2] + ("AA" if not token.endswith("AA") else "BB")
    r = await unauthenticated_client.post("/api/search-alerts/unsubscribe", params={"token": bad})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_flag_off(unauthenticated_client, async_session, monkeypatch, seeker):
    from app.routers import search_alerts
    from app.services.search_alert_service import settings
    monkeypatch.setattr(search_alerts.settings, "enable_search_alerts", False)
    h = await _auth(unauthenticated_client, seeker)
    assert (await unauthenticated_client.get("/api/search-alerts", headers=h)).status_code == 404
    assert (await unauthenticated_client.post("/api/search-alerts", json=BODY, headers=h)).status_code == 404
    assert (await unauthenticated_client.delete(f"/api/search-alerts/{uuid.uuid4()}", headers=h)).status_code == 404
    # links in emails already sent keep working
    alert = SearchAlert(user_id=seeker.id, latitude=1, longitude=1, radius_miles=10)
    async_session.add(alert)
    await async_session.commit()
    token = rules.make_unsubscribe_token(settings.secret_key, alert.id)
    r = await unauthenticated_client.post("/api/search-alerts/unsubscribe", params={"token": token})
    assert r.status_code == 200
