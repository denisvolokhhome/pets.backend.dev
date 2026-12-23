"""Litter weight log API: batch weighing, deltas, history, ownership and validation."""
from datetime import date, datetime, timedelta, timezone

import bcrypt
import pytest

from app.models.breeding import Breeding
from app.models.offspring import Offspring
from app.models.user import User


async def _auth(client, user):
    r = await client.post("/api/auth/jwt/login", data={"username": user.email, "password": "testpass123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _user(session, email, is_breeder=True):
    u = User(email=email, hashed_password=bcrypt.hashpw(b"testpass123", bcrypt.gensalt()).decode(),
             name=email.split("@")[0], is_active=True, is_superuser=False, is_verified=True,
             is_breeder=is_breeder)
    session.add(u)
    await session.commit()
    return u


async def _litter(session, owner, names):
    b = Breeding(user_id=owner.id, date_of_litter=date(2026, 12, 1), status="Started", is_active=True)
    session.add(b)
    await session.commit()
    pups = []
    for i, name in enumerate(names):
        o = Offspring(breeding_id=b.id, user_id=owner.id, name=name, gender="Male" if i % 2 else "Female",
                      date_of_birth=date(2026, 12, 1), status="Available")
        session.add(o)
        await session.commit()
        pups.append(o)
    return b, pups


@pytest.fixture
async def hb(unauthenticated_client, test_breeder):
    return await _auth(unauthenticated_client, test_breeder)


@pytest.fixture
async def litter(async_session, test_breeder):
    return await _litter(async_session, test_breeder, ["Red", "Blue", "Green"])


def _ts(days_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).replace(microsecond=0).isoformat()


@pytest.mark.asyncio
async def test_weigh_whole_litter_and_see_daily_change(unauthenticated_client, litter, hb):
    c = unauthenticated_client
    b, (red, blue, green) = litter
    r = await c.post(f"/api/breedings/{b.id}/weighings", headers=hb, json={
        "measured_at": _ts(1), "unit": "g",
        "entries": [{"offspring_id": str(red.id), "weight": 400}, {"offspring_id": str(blue.id), "weight": 380},
                    {"offspring_id": str(green.id), "weight": 350.5, "note": "  smallest  "}],
    })
    assert r.status_code == 201, r.text
    first = r.json()
    assert [e["offspring_name"] for e in first["entries"]] == ["Red", "Blue", "Green"]
    assert all(e["delta"] is None for e in first["entries"])
    assert first["entries"][2]["note"] == "smallest" and first["entries"][2]["weight"] == 350.5

    r = await c.post(f"/api/breedings/{b.id}/weighings", headers=hb, json={
        "entries": [{"offspring_id": str(red.id), "weight": 450}, {"offspring_id": str(blue.id), "weight": 361},
                    {"offspring_id": str(green.id), "weight": 350.5}],
    })
    assert r.status_code == 201, r.text
    today = {e["offspring_name"]: e for e in r.json()["entries"]}
    assert today["Red"]["delta_grams"] == 50.0 and today["Red"]["delta_percent"] == 12.5
    assert today["Blue"]["delta_grams"] == -19.0 and today["Blue"]["delta_percent"] == -5.0
    assert today["Green"]["delta_grams"] == 0.0
    assert today["Red"]["previous_weight_grams"] == 400.0

    log = (await c.get(f"/api/breedings/{b.id}/weights", headers=hb)).json()
    assert [w["weighing_id"] for w in log["weighings"]] == [r.json()["weighing_id"], first["weighing_id"]]
    latest = {o["name"]: o["latest"] for o in log["offspring"]}
    assert latest["Red"]["weight"] == 450 and latest["Blue"]["delta_grams"] == -19.0

    hist = (await c.get(f"/api/offsprings/{red.id}/weights", headers=hb)).json()
    assert [e["weight"] for e in hist["entries"]] == [400, 450]
    assert hist["breeding_id"] == b.id


@pytest.mark.asyncio
async def test_partial_weighing_and_unit(unauthenticated_client, litter, hb):
    c = unauthenticated_client
    b, (red, blue, _) = litter
    await c.post(f"/api/breedings/{b.id}/weighings", headers=hb,
                 json={"measured_at": _ts(2), "entries": [{"offspring_id": str(red.id), "weight": 900}]})
    r = await c.post(f"/api/breedings/{b.id}/weighings", headers=hb,
                     json={"unit": "kg", "entries": [{"offspring_id": str(red.id), "weight": "1.08"}]})
    e = r.json()["entries"][0]
    assert e["unit"] == "kg" and e["weight_grams"] == 1080.0 and e["delta"] == 0.18 and e["delta_percent"] == 20.0
    log = (await c.get(f"/api/breedings/{b.id}/weights", headers=hb)).json()
    assert {o["name"]: o["latest"] for o in log["offspring"]}["Blue"] is None


@pytest.mark.asyncio
async def test_validation(unauthenticated_client, async_session, test_breeder, litter, hb):
    c = unauthenticated_client
    b, (red, blue, _) = litter
    _, (stranger,) = await _litter(async_session, test_breeder, ["Other litter"])
    url = f"/api/breedings/{b.id}/weighings"
    bad = [
        {"entries": []},
        {"entries": [{"offspring_id": str(red.id), "weight": 0}]},
        {"entries": [{"offspring_id": str(red.id), "weight": -5}]},
        {"entries": [{"offspring_id": str(red.id), "weight": 1}, {"offspring_id": str(red.id), "weight": 2}]},
        {"unit": "stone", "entries": [{"offspring_id": str(red.id), "weight": 1}]},
        {"measured_at": "2026-12-01T10:00:00", "entries": [{"offspring_id": str(red.id), "weight": 1}]},
        {"measured_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
         "entries": [{"offspring_id": str(red.id), "weight": 1}]},
        {"unit": "kg", "entries": [{"offspring_id": str(red.id), "weight": 400}]},
        {"entries": [{"offspring_id": str(stranger.id), "weight": 300}]},
    ]
    for body in bad:
        r = await c.post(url, headers=hb, json=body)
        assert r.status_code == 422, (body, r.text)
    log = (await c.get(f"/api/breedings/{b.id}/weights", headers=hb)).json()
    assert log["weighings"] == []


@pytest.mark.asyncio
async def test_only_litter_owner(unauthenticated_client, async_session, litter, hb, test_pet_seeker):
    c = unauthenticated_client
    b, (red, *_rest) = litter
    created = (await c.post(f"/api/breedings/{b.id}/weighings", headers=hb,
                            json={"entries": [{"offspring_id": str(red.id), "weight": 300}]})).json()
    entry_id = created["entries"][0]["id"]

    other = await _auth(c, await _user(async_session, "other-breeder@example.com"))
    assert (await c.get(f"/api/breedings/{b.id}/weights", headers=other)).status_code == 404
    assert (await c.post(f"/api/breedings/{b.id}/weighings", headers=other,
                         json={"entries": [{"offspring_id": str(red.id), "weight": 1}]})).status_code == 404
    assert (await c.get(f"/api/offsprings/{red.id}/weights", headers=other)).status_code == 404
    assert (await c.patch(f"/api/offspring-weights/{entry_id}", headers=other, json={"weight": 1})).status_code == 404
    assert (await c.delete(f"/api/offspring-weights/{entry_id}", headers=other)).status_code == 404
    assert (await c.delete(f"/api/breedings/{b.id}/weighings/{created['weighing_id']}",
                           headers=other)).status_code == 404
    assert (await c.patch(f"/api/breedings/{b.id}/weighings/{created['weighing_id']}", headers=other,
                          json={"measured_at": _ts(1)})).status_code == 404
    # Nothing changed for the owner
    log = (await c.get(f"/api/breedings/{b.id}/weights", headers=hb)).json()
    assert [e["id"] for w in log["weighings"] for e in w["entries"]] == [entry_id]
    assert log["weighings"][0]["measured_at"] == created["measured_at"]

    seeker = await _auth(c, test_pet_seeker)
    assert (await c.get(f"/api/breedings/{b.id}/weights", headers=seeker)).status_code == 403
    assert (await c.get(f"/api/breedings/{b.id}/weights")).status_code == 401


@pytest.mark.asyncio
async def test_correct_move_and_delete(unauthenticated_client, litter, hb):
    c = unauthenticated_client
    b, (red, blue, _) = litter
    w1 = (await c.post(f"/api/breedings/{b.id}/weighings", headers=hb, json={
        "measured_at": _ts(2), "entries": [{"offspring_id": str(red.id), "weight": 400},
                                           {"offspring_id": str(blue.id), "weight": 380}]})).json()
    w2 = (await c.post(f"/api/breedings/{b.id}/weighings", headers=hb, json={
        "measured_at": _ts(1), "entries": [{"offspring_id": str(red.id), "weight": 4500}]})).json()

    # Fix a typo: 4500 -> 450, note cleared
    entry = w2["entries"][0]
    r = await c.patch(f"/api/offspring-weights/{entry['id']}", headers=hb, json={"weight": 450, "note": "re-weighed"})
    assert r.status_code == 200 and r.json()["delta_grams"] == 50.0 and r.json()["note"] == "re-weighed"
    assert (await c.patch(f"/api/offspring-weights/{entry['id']}", headers=hb,
                          json={"weight": 4500})).status_code == 200
    assert (await c.patch(f"/api/offspring-weights/{entry['id']}", headers=hb,
                          json={"weight": 450, "unit": "g"})).status_code == 200  # same unit is fine

    # Move the first weighing after the second: deltas follow time order
    r = await c.patch(f"/api/breedings/{b.id}/weighings/{w1['weighing_id']}", headers=hb,
                      json={"measured_at": _ts(0)})
    assert r.status_code == 200
    moved_red = next(e for e in r.json()["entries"] if e["offspring_id"] == str(red.id))
    assert moved_red["delta_grams"] == -50.0

    assert (await c.delete(f"/api/breedings/{b.id}/weighings/{w1['weighing_id']}", headers=hb)).status_code == 204
    assert (await c.delete(f"/api/breedings/{b.id}/weighings/{w1['weighing_id']}", headers=hb)).status_code == 404
    assert (await c.delete(f"/api/offspring-weights/{entry['id']}", headers=hb)).status_code == 204
    log = (await c.get(f"/api/breedings/{b.id}/weights", headers=hb)).json()
    assert log["weighings"] == [] and all(o["latest"] is None for o in log["offspring"])


@pytest.mark.asyncio
async def test_one_weighing_keeps_one_unit(unauthenticated_client, litter, hb):
    c = unauthenticated_client
    b, (red, blue, _) = litter
    w = (await c.post(f"/api/breedings/{b.id}/weighings", headers=hb, json={
        "unit": "g", "entries": [{"offspring_id": str(red.id), "weight": 400},
                                 {"offspring_id": str(blue.id), "weight": 380}]})).json()
    red_entry = w["entries"][0]
    r = await c.patch(f"/api/offspring-weights/{red_entry['id']}", headers=hb, json={"weight": "0.41", "unit": "kg"})
    assert r.status_code == 422 and "recorded in g" in r.text
    r = await c.patch(f"/api/offspring-weights/{red_entry['id']}", headers=hb, json={"unit": "kg"})
    assert r.status_code == 422
    log = (await c.get(f"/api/breedings/{b.id}/weights", headers=hb)).json()
    assert {e["unit"] for e in log["weighings"][0]["entries"]} == {"g"}
    assert log["weighings"][0]["entries"][0]["weight"] == 400
    # 150 kg cap still applies to corrections
    r = await c.patch(f"/api/offspring-weights/{red_entry['id']}", headers=hb, json={"weight": 200000})
    assert r.status_code == 422

