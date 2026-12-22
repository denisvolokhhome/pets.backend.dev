"""
Saved search alerts: CRUD for pet seekers, token unsubscribe, and the digest sweep.

Matching runs in a periodic background sweep (`start_search_alert_loop`, started
from the FastAPI lifespan) rather than when a breeder publishes an offspring:
offspring become available through several write paths (create, edit, publish
toggle, reservation release), the sweep catches all of them through
`Offspring.listed_at`, keeps geo queries and SMTP off request threads, and
batches new pets into a digest. Each alert emails at most once per
DIGEST_INTERVAL. `SearchAlertDelivery` (unique per user + offspring) makes
sure a user hears about a given pet once, however many alerts match it.

Concurrency follows breeding_reminder_service: an alert is claimed with a
conditional UPDATE on `last_notified_at` and its deliveries are recorded
before the email goes out; if sending fails both are rolled back so the next
sweep retries.
"""
import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database import async_session_maker
from app.models.breed import Breed
from app.models.location import Location
from app.models.offspring import Offspring
from app.models.search_alert import SearchAlert, SearchAlertDelivery
from app.models.user import User
from app.schemas.search_alert import SearchAlertCreate
from app.services import search_alert_rules as rules
from app.services.email_service import EmailService
from app.services.search_alert_email import AlertDigest, PetCard, render_html, render_text

logger = logging.getLogger(__name__)

settings = Settings()
email_service = EmailService(settings)

PET_SEEKER = "pet_seeker"


def is_pet_seeker(user: User) -> bool:
    return user.account_type == PET_SEEKER


def describe(alert: SearchAlert) -> str:
    breed = alert.breed
    return rules.describe_criteria(
        animal_kind=alert.animal_kind,
        breed_name=breed.name if breed else None,
        breed_kind=breed.kind if breed else None,
        radius_miles=alert.radius_miles,
        zip_code=alert.zip_code,
        location_label=alert.location_label,
    )


def to_read(alert: SearchAlert) -> dict:
    return {
        "id": alert.id,
        "latitude": alert.latitude,
        "longitude": alert.longitude,
        "radius": alert.radius_miles,
        "zip_code": alert.zip_code,
        "location_label": alert.location_label,
        "breed_id": alert.breed_id,
        "breed_name": alert.breed.name if alert.breed else None,
        "animal_kind": alert.animal_kind,
        "description": describe(alert),
        "is_active": alert.is_active,
        "created_at": alert.created_at,
        "last_notified_at": alert.last_notified_at,
    }


def _same_criteria(alert: SearchAlert, data: SearchAlertCreate) -> bool:
    return (
        round(alert.latitude, 4) == round(data.latitude, 4)
        and round(alert.longitude, 4) == round(data.longitude, 4)
        and alert.radius_miles == data.radius
        and alert.breed_id == data.breed_id
        and alert.animal_kind == data.animal_kind
    )


class SearchAlertService:

    async def list_alerts(self, db: AsyncSession, user: User) -> list[SearchAlert]:
        return list((await db.execute(
            select(SearchAlert)
            .where(SearchAlert.user_id == user.id, SearchAlert.is_active.is_(True))
            .order_by(SearchAlert.created_at.desc())
        )).scalars().all())

    async def create_alert(
        self, db: AsyncSession, user: User, data: SearchAlertCreate
    ) -> tuple[SearchAlert, bool]:
        """Save an alert. Returns (alert, created); an identical active alert is returned as is."""
        if data.breed_id is not None:
            breed = await db.get(Breed, data.breed_id)
            if breed is None:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unknown breed")
            if data.animal_kind and breed.kind != data.animal_kind:
                raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    detail="Breed does not match animal_kind")

        active = await self.list_alerts(db, user)
        for alert in active:
            if _same_criteria(alert, data):
                return alert, False
        if len(active) >= rules.MAX_ACTIVE_ALERTS_PER_USER:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="SEARCH_ALERT_LIMIT_REACHED")

        alert = SearchAlert(
            user_id=user.id,
            latitude=data.latitude,
            longitude=data.longitude,
            radius_miles=data.radius,
            zip_code=data.zip_code,
            location_label=data.location_label,
            breed_id=data.breed_id,
            animal_kind=data.animal_kind,
        )
        db.add(alert)
        await db.commit()
        await db.refresh(alert, ["breed"])
        return alert, True

    async def delete_alert(self, db: AsyncSession, user: User, alert_id: uuid.UUID) -> None:
        alert = await db.get(SearchAlert, alert_id)
        if alert is None or alert.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Search alert not found")
        await db.delete(alert)
        await db.commit()

    async def unsubscribe(self, db: AsyncSession, token: str) -> Optional[SearchAlert]:
        """Deactivate the alert a valid token names. None if the token is invalid or the alert is gone."""
        alert_id = rules.read_unsubscribe_token(settings.secret_key, token)
        if alert_id is None:
            return None
        alert = await db.get(SearchAlert, alert_id)
        if alert is None:
            return None
        if alert.is_active:
            alert.is_active = False
            alert.unsubscribed_at = datetime.now(timezone.utc)
            await db.commit()
        return alert


search_alert_service = SearchAlertService()


# ── matching & digest sweep ─────────────────────────────────────────

@dataclass
class _Match:
    offspring: Offspring
    city: Optional[str]
    state: Optional[str]
    breeder_name: str


def _match_filter(alert: SearchAlert):
    """(nearest-location subquery, WHERE clauses) for offspring this alert should announce."""
    point = func.ST_SetSRID(func.ST_MakePoint(alert.longitude, alert.latitude), 4326)
    distance = func.ST_Distance(Location.coordinates, point, True)
    nearest = (
        select(
            Location.user_id.label("breeder_id"),
            Location.city.label("city"),
            Location.state.label("state"),
        )
        .where(
            Location.location_type == "user",
            Location.is_published.is_(True),
            Location.coordinates.isnot(None),
            func.ST_DWithin(Location.coordinates, point, alert.radius_miles * 1609.34, True),
        )
        .distinct(Location.user_id)
        .order_by(Location.user_id, distance)
        .subquery()
    )
    where = [
        Offspring.status == "Available",
        Offspring.is_published.is_(True),
        Offspring.listed_at.isnot(None),
        Offspring.listed_at > alert.created_at,
        Offspring.user_id != alert.user_id,
        User.is_active.is_(True),
        ~exists().where(
            SearchAlertDelivery.user_id == alert.user_id,
            SearchAlertDelivery.offspring_id == Offspring.id,
        ),
    ]
    if alert.breed_id:
        where.append(Offspring.breed_id == alert.breed_id)
    if alert.animal_kind:
        where.append(Offspring.breed_id.in_(select(Breed.id).where(Breed.kind == alert.animal_kind)))
    return nearest, where


async def find_matches(db: AsyncSession, alert: SearchAlert) -> tuple[list[_Match], int]:
    """Newest matches (at most MAX_PETS_PER_EMAIL) and the total number of matches."""
    nearest, where = _match_filter(alert)
    base = (
        select(Offspring.id)
        .join(nearest, nearest.c.breeder_id == Offspring.user_id)
        .join(User, User.id == Offspring.user_id)
        .where(*where)
    )
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    if not total:
        return [], 0
    rows = (await db.execute(
        select(Offspring, nearest.c.city, nearest.c.state, User.breedery_name, User.name)
        .join(nearest, nearest.c.breeder_id == Offspring.user_id)
        .join(User, User.id == Offspring.user_id)
        .where(*where)
        .order_by(Offspring.listed_at.desc(), Offspring.id)
        .limit(rules.MAX_PETS_PER_EMAIL)
    )).all()
    return [
        _Match(offspring=o, city=city, state=state, breeder_name=kennel or person or "Breeder")
        for o, city, state, kennel, person in rows
    ], total


def _pet_card(m: _Match) -> PetCard:
    o = m.offspring
    breed_name = o.breed.name if o.breed else None
    image = o.primary_image
    image_url = rules.absolute_url(
        f"{settings.storage_url.rstrip('/')}/{image.image_path}" if image else None,
        settings.public_api_url,
    )
    place = ", ".join(p for p in (m.city, m.state) if p) or None
    return PetCard(
        name=o.name or breed_name or "New pet",
        gender_age=f"{o.gender}, {o.age}" + (f" · {breed_name}" if breed_name and o.name else ""),
        place=place,
        cared_for_by=m.breeder_name,
        details_url=rules.offspring_url(settings.frontend_url, o.id),
        image_url=image_url,
    )


def build_digest(alert: SearchAlert, matches: list[_Match], total: int) -> AlertDigest:
    token = rules.make_unsubscribe_token(settings.secret_key, alert.id)
    return AlertDigest(
        criteria=describe(alert),
        pets=[_pet_card(m) for m in matches],
        more_count=max(0, total - len(matches)),
        search_url=rules.search_url(
            settings.frontend_url, zip_code=alert.zip_code, radius_miles=alert.radius_miles,
            animal_kind=alert.animal_kind, breed_id=alert.breed_id,
        ),
        unsubscribe_url=rules.unsubscribe_page_url(settings.frontend_url, token),
    )


def _unsubscribe_headers(alert: SearchAlert) -> dict[str, str]:
    """RFC 8058 one-click unsubscribe (needs the API's public origin)."""
    if not settings.public_api_url:
        return {}
    token = rules.make_unsubscribe_token(settings.secret_key, alert.id)
    url = f"{settings.public_api_url.rstrip('/')}/api/search-alerts/unsubscribe?token={token}"
    return {"List-Unsubscribe": f"<{url}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}


async def _release(db: AsyncSession, alert_id: uuid.UUID, previous: Optional[datetime],
                   user_id: uuid.UUID, offspring_ids: list[uuid.UUID]) -> None:
    """Undo a claim (and its deliveries) so the next sweep retries."""
    try:
        if offspring_ids:
            await db.execute(delete(SearchAlertDelivery).where(
                SearchAlertDelivery.user_id == user_id,
                SearchAlertDelivery.offspring_id.in_(offspring_ids),
            ))
        await db.execute(
            update(SearchAlert).where(SearchAlert.id == alert_id)
            .values(last_notified_at=previous)
            .execution_options(synchronize_session=False)
        )
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception("Could not release search alert claim %s", alert_id)


async def _process_alert(db: AsyncSession, alert_id: uuid.UUID, now: datetime) -> bool:
    """Send this alert's digest if it has new matches. True if an email went out."""
    alert = (await db.execute(
        select(SearchAlert).where(SearchAlert.id == alert_id).execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if alert is None or not alert.is_active or not rules.digest_due(alert.last_notified_at, now):
        return False
    user = await db.get(User, alert.user_id)
    if user is None or not user.email:
        return False

    matches, total = await find_matches(db, alert)
    if not matches:
        return False

    previous = alert.last_notified_at
    claimed = (await db.execute(
        update(SearchAlert)
        .where(
            SearchAlert.id == alert_id,
            SearchAlert.is_active.is_(True),
            or_(SearchAlert.last_notified_at.is_(None),
                SearchAlert.last_notified_at <= rules.digest_cutoff(now)),
        )
        .values(last_notified_at=now)
        .returning(SearchAlert.id)
        .execution_options(synchronize_session=False)
    )).scalar_one_or_none()
    if claimed is None:
        await db.rollback()
        return False  # another sweep got it first
    inserted = set((await db.execute(
        pg_insert(SearchAlertDelivery)
        .values([
            {"id": uuid.uuid4(), "user_id": alert.user_id, "offspring_id": m.offspring.id, "alert_id": alert.id}
            for m in matches
        ])
        .on_conflict_do_nothing(constraint="uq_search_alert_deliveries_user_offspring")
        .returning(SearchAlertDelivery.offspring_id)
    )).scalars().all())
    await db.commit()

    matches = [m for m in matches if m.offspring.id in inserted]
    if not matches:
        await _release(db, alert_id, previous, alert.user_id, [])
        return False

    claimed_ids = [m.offspring.id for m in matches]
    try:
        digest = build_digest(alert, matches, total)
        sent = await email_service.send_email(
            to=user.email,
            subject=digest.subject,
            html=render_html(digest),
            text=render_text(digest),
            headers=_unsubscribe_headers(alert),
        )
    except Exception:
        # The claim and deliveries are already committed: undo them or these pets are never sent.
        await db.rollback()
        await _release(db, alert_id, previous, alert.user_id, claimed_ids)
        raise
    if not sent:
        await _release(db, alert_id, previous, alert.user_id, claimed_ids)
        return False
    return True


async def run_sweep(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """Email every due alert that has new matches. Returns the number of emails sent."""
    now = now or datetime.now(timezone.utc)
    candidates = (await db.execute(
        select(SearchAlert.id)
        .join(User, User.id == SearchAlert.user_id)
        .where(
            SearchAlert.is_active.is_(True),
            User.is_active.is_(True),
            User.account_type == PET_SEEKER,
            or_(SearchAlert.last_notified_at.is_(None),
                SearchAlert.last_notified_at <= rules.digest_cutoff(now)),
        )
        .order_by(SearchAlert.last_notified_at.asc().nullsfirst(), SearchAlert.created_at)
    )).scalars().all()

    sent = 0
    for alert_id in candidates:
        try:
            if await _process_alert(db, alert_id, now):
                sent += 1
        except Exception:
            await db.rollback()
            logger.exception("Search alert digest failed for alert %s", alert_id)
    return sent


async def _loop(interval_seconds: int) -> None:
    while True:
        try:
            if email_service.is_configured:
                async with async_session_maker() as db:
                    sent = await run_sweep(db)
                if sent:
                    logger.info("Sent %d search alert digest(s)", sent)
            else:
                logger.debug("SMTP not configured — search alert sweep skipped")
        except Exception:
            logger.exception("Search alert sweep failed")
        await asyncio.sleep(interval_seconds)


def start_search_alert_loop(interval_seconds: int) -> "asyncio.Task[None]":
    return asyncio.create_task(_loop(interval_seconds), name="search-alerts")


async def stop_search_alert_loop(task: "asyncio.Task[None]") -> None:
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
