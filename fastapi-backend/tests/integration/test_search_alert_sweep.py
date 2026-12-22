"""Search alert digest sweep: matching, dedupe, daily throttle and retry on failed sends."""
from datetime import date, datetime, timedelta, timezone

import pytest
from geoalchemy2.elements import WKTElement
from sqlalchemy import select

from app.models.breed import Breed
from app.models.breeding import Breeding
from app.models.location import Location
from app.models.offspring import Offspring
from app.models.offspring_image import OffspringImage
from app.models.search_alert import SearchAlert, SearchAlertDelivery
from app.services import search_alert_service as svc
from app.services.offspring_reservation import release_offspring

LAT, LNG = 30.19, -98.09          # breeder's kennel (Austin, TX)
FAR_LAT, FAR_LNG = 40.71, -74.0   # New York


@pytest.fixture
def sent(monkeypatch):
    """Capture emails instead of sending them."""
    outbox = []

    async def fake_send(**kw):
        outbox.append(kw)
        return True

    monkeypatch.setattr(svc.email_service, "send_email", fake_send)
    monkeypatch.setattr(svc.settings, "frontend_url", "https://breedly.us")
    monkeypatch.setattr(svc.settings, "public_api_url", "https://api.breedly.us")
    return outbox


@pytest.fixture
async def seeker(async_session, test_pet_seeker):
    test_pet_seeker.account_type = "pet_seeker"
    await async_session.commit()
    return test_pet_seeker


@pytest.fixture
async def kennel(async_session, test_breeder):
    test_breeder.breedery_name = "Sunny Paws Kennel"
    async_session.add(Location(
        user_id=test_breeder.id, name="Kennel", address1="1 Rd", city="Austin", state="TX",
        country="US", zipcode="78701", location_type="user", is_published=True,
        latitude=LAT, longitude=LNG, coordinates=WKTElement(f"POINT({LNG} {LAT})", srid=4326),
    ))
    await async_session.commit()
    return test_breeder


async def _alert(session, user, **kw):
    fields = dict(user_id=user.id, latitude=30.20, longitude=-98.10, radius_miles=50, zip_code="78701")
    fields.update(kw)
    alert = SearchAlert(**fields)
    session.add(alert)
    await session.commit()
    return alert


async def _offspring(session, breeder, breed, *, name="Willie", status="Available", published=True, image=None):
    breeding = Breeding(user_id=breeder.id, date_of_litter=date(2026, 11, 1), is_active=True, status="Started")
    session.add(breeding)
    await session.flush()
    o = Offspring(breeding_id=breeding.id, user_id=breeder.id, breed_id=breed.id, name=name, gender="Male",
                  date_of_birth=date.today() - timedelta(weeks=8), status=status, is_published=published)
    session.add(o)
    await session.flush()
    if image:
        session.add(OffspringImage(offspring_id=o.id, image_path=image, is_primary=True))
    await session.commit()
    return o


def _now(hours=0):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


@pytest.mark.asyncio
async def test_new_pet_sends_one_digest(async_session, sent, seeker, kennel, test_breed):
    alert = await _alert(async_session, seeker, breed_id=test_breed.id, animal_kind="dog")
    o = await _offspring(async_session, kennel, test_breed, image="offspring/w.jpg")

    assert await svc.run_sweep(async_session, _now()) == 1
    [mail] = sent
    assert mail["to"] == seeker.email
    assert mail["subject"] == "New Pet Alert: a new pet matches your search"
    html = mail["html"]
    assert "Dogs: Test Breed — within 50 miles of ZIP 78701" in html
    assert "Willie" in html and "Austin, TX" in html and "Sunny Paws Kennel" in html
    assert f"https://breedly.us/offspring/{o.id}" in html
    assert "https://api.breedly.us/storage/offspring/w.jpg" in html
    assert "https://breedly.us/search-alerts/unsubscribe?token=" in html
    assert "Cared for by: Sunny Paws Kennel" in mail["text"]
    assert mail["headers"]["List-Unsubscribe"].startswith("<https://api.breedly.us/api/search-alerts/unsubscribe?token=")
    assert mail["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    await async_session.refresh(alert)
    assert alert.last_notified_at is not None
    deliveries = (await async_session.execute(select(SearchAlertDelivery))).scalars().all()
    assert [(d.user_id, d.offspring_id, d.alert_id) for d in deliveries] == [(seeker.id, o.id, alert.id)]


@pytest.mark.asyncio
async def test_pets_listed_before_the_alert_are_not_announced(async_session, sent, seeker, kennel, test_breed):
    await _offspring(async_session, kennel, test_breed)
    await _alert(async_session, seeker)
    assert await svc.run_sweep(async_session, _now()) == 0
    assert sent == []


@pytest.mark.asyncio
async def test_at_most_one_digest_a_day_and_each_pet_once(async_session, sent, seeker, kennel, test_breed):
    await _alert(async_session, seeker)
    await _offspring(async_session, kennel, test_breed, name="First")
    assert await svc.run_sweep(async_session, _now()) == 1

    await _offspring(async_session, kennel, test_breed, name="Second")
    assert await svc.run_sweep(async_session, _now(hours=2)) == 0      # throttled
    assert await svc.run_sweep(async_session, _now(hours=25)) == 1     # next day
    assert len(sent) == 2
    assert "Second" in sent[1]["html"] and "First" not in sent[1]["html"]

    assert await svc.run_sweep(async_session, _now(hours=50)) == 0     # nothing new


@pytest.mark.asyncio
async def test_two_alerts_same_pet_one_email(async_session, sent, seeker, kennel, test_breed):
    await _alert(async_session, seeker, radius_miles=20)
    await _alert(async_session, seeker, radius_miles=60)
    await _offspring(async_session, kennel, test_breed)
    assert await svc.run_sweep(async_session, _now()) == 1
    assert len(sent) == 1


@pytest.mark.asyncio
async def test_filters(async_session, sent, seeker, kennel, test_breed):
    cat_breed = Breed(name="Persian", kind="cat")
    other_dog = Breed(name="Beagle", kind="dog")
    async_session.add_all([cat_breed, other_dog])
    await async_session.commit()
    await _alert(async_session, seeker, breed_id=test_breed.id)
    await _alert(async_session, seeker, animal_kind="cat", radius_miles=10)
    await _alert(async_session, seeker, latitude=FAR_LAT, longitude=FAR_LNG, radius_miles=60)
    await _offspring(async_session, kennel, other_dog)                         # wrong breed / kind
    await _offspring(async_session, kennel, test_breed, published=False)       # hidden
    await _offspring(async_session, kennel, test_breed, status="Reserved")     # not available
    assert await svc.run_sweep(async_session, _now()) == 0

    await _offspring(async_session, kennel, cat_breed, name="Kitty")
    assert await svc.run_sweep(async_session, _now()) == 1
    assert "Kitty" in sent[0]["html"] and "Cats — within 10 miles" in sent[0]["html"]


@pytest.mark.asyncio
async def test_publishing_later_counts_as_new(async_session, sent, seeker, kennel, test_breed):
    hidden = await _offspring(async_session, kennel, test_breed, published=False)
    assert hidden.listed_at is None
    await _alert(async_session, seeker)
    hidden.is_published = True
    await async_session.commit()
    assert hidden.listed_at is not None
    assert await svc.run_sweep(async_session, _now()) == 1


@pytest.mark.asyncio
async def test_released_reservation_counts_as_new(async_session, sent, seeker, kennel, test_breed):
    o = await _offspring(async_session, kennel, test_breed, status="Reserved")
    await _alert(async_session, seeker)
    await release_offspring(async_session, offspring_id=o.id, breeder_id=kennel.id)
    await async_session.commit()
    assert await svc.run_sweep(async_session, _now(hours=1)) == 1


@pytest.mark.asyncio
async def test_failed_send_is_retried(async_session, monkeypatch, sent, seeker, kennel, test_breed):
    alert = await _alert(async_session, seeker)
    await _offspring(async_session, kennel, test_breed)

    async def failing(**kw):
        return False
    monkeypatch.setattr(svc.email_service, "send_email", failing)
    assert await svc.run_sweep(async_session, _now()) == 0
    await async_session.refresh(alert)
    assert alert.last_notified_at is None
    assert (await async_session.execute(select(SearchAlertDelivery))).scalars().all() == []

    async def ok(**kw):
        sent.append(kw)
        return True
    monkeypatch.setattr(svc.email_service, "send_email", ok)
    assert await svc.run_sweep(async_session, _now()) == 1


@pytest.mark.asyncio
async def test_inactive_alerts_and_non_seekers_are_skipped(async_session, sent, seeker, kennel, test_breed):
    await _alert(async_session, seeker, is_active=False)
    await _offspring(async_session, kennel, test_breed)
    assert await svc.run_sweep(async_session, _now()) == 0

    await _alert(async_session, seeker)
    seeker.account_type = "breeder"   # converted to a breeder account
    await async_session.commit()
    await _offspring(async_session, kennel, test_breed, name="Later")
    assert await svc.run_sweep(async_session, _now()) == 0
    assert sent == []


@pytest.mark.asyncio
async def test_digest_caps_pets_and_counts_the_rest(async_session, sent, seeker, kennel, test_breed):
    from app.services.search_alert_rules import MAX_PETS_PER_EMAIL
    await _alert(async_session, seeker)
    for i in range(MAX_PETS_PER_EMAIL + 2):
        await _offspring(async_session, kennel, test_breed, name=f"Pup{i}")
    assert await svc.run_sweep(async_session, _now()) == 1
    assert "2 more pets" in sent[0]["html"]
    assert sent[0]["subject"] == f"New Pet Alert: {MAX_PETS_PER_EMAIL + 2} new pets match your search"
    delivered = (await async_session.execute(select(SearchAlertDelivery))).scalars().all()
    assert len(delivered) == MAX_PETS_PER_EMAIL
    # the rest lead the next day's digest
    assert await svc.run_sweep(async_session, _now(hours=25)) == 1
    assert sent[1]["subject"] == "New Pet Alert: 2 new pets match your search"


@pytest.mark.asyncio
async def test_error_while_sending_releases_the_claim(async_session, monkeypatch, sent, seeker, kennel, test_breed):
    alert = await _alert(async_session, seeker)
    await _offspring(async_session, kennel, test_breed)

    async def boom(**kw):
        raise RuntimeError("smtp exploded")
    monkeypatch.setattr(svc.email_service, "send_email", boom)
    assert await svc.run_sweep(async_session, _now()) == 0   # logged, sweep goes on
    await async_session.refresh(alert)
    assert alert.last_notified_at is None
    assert (await async_session.execute(select(SearchAlertDelivery))).scalars().all() == []
