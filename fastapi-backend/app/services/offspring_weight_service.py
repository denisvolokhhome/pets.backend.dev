"""Litter weight log: batch weighings, per-offspring history and day-to-day change.

Everything is scoped to the breeder who owns the litter (breeding); other users get 404.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.breeding import Breeding
from app.models.offspring import Offspring
from app.models.offspring_weight import OffspringWeight
from app.models.user import User
from app.schemas.offspring_weight import (
    LitterOffspringWeight,
    LitterWeightLogRead,
    OffspringWeightHistoryRead,
    WeighingCreate,
    WeighingRead,
    WeighingUpdate,
    WeightEntryRead,
    WeightEntryUpdate,
)
from app.services import offspring_weight_rules as rules

# A phone clock a few minutes ahead must not be refused
FUTURE_TOLERANCE = timedelta(minutes=10)


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message)


def _clean(text: Optional[str]) -> Optional[str]:
    text = (text or "").strip()
    return text or None


def _check_weight(weight: Decimal, unit: str) -> None:
    if rules.to_grams(weight, unit) > rules.MAX_WEIGHT_GRAMS:
        raise _unprocessable(f"Weight {weight} {unit} is too large; check the unit")


def _check_time(measured_at: datetime, now: datetime) -> None:
    if measured_at > now + FUTURE_TOLERANCE:
        raise _unprocessable("measured_at cannot be in the future")


def _point(e: OffspringWeight) -> rules.WeightPoint:
    return rules.WeightPoint(id=e.id, offspring_id=e.offspring_id, weight=Decimal(e.weight), unit=e.unit,
                             measured_at=e.measured_at, created_at=e.created_at)


def _read(e: OffspringWeight, change: rules.WeightChange, names: dict) -> WeightEntryRead:
    return WeightEntryRead(
        id=e.id, weighing_id=e.weighing_id, offspring_id=e.offspring_id,
        offspring_name=names.get(e.offspring_id), weight=float(e.weight), unit=e.unit,
        weight_grams=change.weight_grams, measured_at=e.measured_at, note=e.note,
        previous_entry_id=change.previous_entry_id, previous_weight_grams=change.previous_weight_grams,
        previous_measured_at=change.previous_measured_at, delta=change.delta,
        delta_grams=change.delta_grams, delta_percent=change.delta_percent,
        created_by_id=e.created_by_id, created_at=e.created_at,
    )


class OffspringWeightService:

    async def _owned_breeding(self, db: AsyncSession, breeder: User, breeding_id: int) -> Breeding:
        breeding = (await db.execute(
            select(Breeding).where(Breeding.id == breeding_id, Breeding.user_id == breeder.id)
        )).scalar_one_or_none()
        if breeding is None:
            raise _not_found("Breeding")
        return breeding

    async def _litter(self, db: AsyncSession, breeding_id: int) -> list[Offspring]:
        result = await db.execute(
            select(Offspring).where(Offspring.breeding_id == breeding_id)
            .order_by(Offspring.created_at, Offspring.id)
        )
        return list(result.scalars().all())

    async def _entries(self, db: AsyncSession, **where) -> list[OffspringWeight]:
        stmt = select(OffspringWeight).execution_options(populate_existing=True)
        for column, value in where.items():
            stmt = stmt.where(getattr(OffspringWeight, column) == value)
        return list((await db.execute(stmt)).scalars().all())

    async def _owned_entry(self, db: AsyncSession, breeder: User, entry_id: uuid.UUID) -> OffspringWeight:
        entry = (await db.execute(
            select(OffspringWeight).join(Breeding, Breeding.id == OffspringWeight.breeding_id)
            .where(OffspringWeight.id == entry_id, Breeding.user_id == breeder.id)
        )).scalar_one_or_none()
        if entry is None:
            raise _not_found("Weight entry")
        return entry

    # ---- reads -------------------------------------------------------------

    async def litter_log(self, db: AsyncSession, breeder: User, breeding_id: int) -> LitterWeightLogRead:
        await self._owned_breeding(db, breeder, breeding_id)
        litter = await self._litter(db, breeding_id)
        names = {o.id: o.name for o in litter}
        entries = await self._entries(db, breeding_id=breeding_id)
        changes = rules.changes(_point(e) for e in entries)

        groups: dict[uuid.UUID, list[OffspringWeight]] = {}
        for e in entries:
            groups.setdefault(e.weighing_id, []).append(e)
        order = {o.id: i for i, o in enumerate(litter)}
        weighings = []
        for weighing_id, group in groups.items():
            group.sort(key=lambda e: (order.get(e.offspring_id, len(order)), str(e.offspring_id)))
            weighings.append(WeighingRead(
                weighing_id=weighing_id, breeding_id=breeding_id,
                measured_at=max(e.measured_at for e in group),
                entries=[_read(e, changes[e.id], names) for e in group],
            ))
        weighings.sort(key=lambda w: (w.measured_at, max(e.created_at for e in w.entries)), reverse=True)

        latest: dict[uuid.UUID, uuid.UUID] = {}  # offspring id -> its newest entry id
        for p in rules.history([_point(e) for e in entries]):
            latest[p.offspring_id] = p.id
        by_id = {e.id: e for e in entries}
        offspring = [
            LitterOffspringWeight(
                offspring_id=o.id, name=o.name, gender=o.gender, status=o.status, date_of_birth=o.date_of_birth,
                latest=(_read(by_id[latest[o.id]], changes[latest[o.id]], names) if o.id in latest else None),
            )
            for o in litter
        ]
        return LitterWeightLogRead(breeding_id=breeding_id, offspring=offspring, weighings=weighings)

    async def offspring_history(self, db: AsyncSession, breeder: User,
                                offspring_id: uuid.UUID) -> OffspringWeightHistoryRead:
        offspring = await db.get(Offspring, offspring_id)
        if offspring is None:
            raise _not_found("Offspring")
        await self._owned_breeding(db, breeder, offspring.breeding_id)
        entries = await self._entries(db, offspring_id=offspring_id)
        changes = rules.changes(_point(e) for e in entries)
        by_id = {e.id: e for e in entries}
        names = {offspring.id: offspring.name}
        return OffspringWeightHistoryRead(
            offspring_id=offspring.id, breeding_id=offspring.breeding_id, name=offspring.name,
            entries=[_read(by_id[p.id], changes[p.id], names) for p in rules.history([_point(e) for e in entries])],
        )

    # ---- writes ------------------------------------------------------------

    async def create_weighing(self, db: AsyncSession, breeder: User, breeding_id: int,
                              data: WeighingCreate, now: Optional[datetime] = None) -> WeighingRead:
        now = now or datetime.now(timezone.utc)
        await self._owned_breeding(db, breeder, breeding_id)
        measured_at = data.measured_at or now
        _check_time(measured_at, now)
        litter_ids = {o.id for o in await self._litter(db, breeding_id)}
        foreign = [str(e.offspring_id) for e in data.entries if e.offspring_id not in litter_ids]
        if foreign:
            raise _unprocessable(f"Offspring not in this litter: {', '.join(foreign)}")
        for e in data.entries:
            _check_weight(e.weight, data.unit)

        weighing_id = uuid.uuid4()
        for e in data.entries:
            db.add(OffspringWeight(
                offspring_id=e.offspring_id, breeding_id=breeding_id, weighing_id=weighing_id,
                weight=e.weight, unit=data.unit, measured_at=measured_at, note=_clean(e.note),
                created_by_id=breeder.id,
            ))
        await db.commit()
        return await self._weighing_for(db, breeder, breeding_id, weighing_id)

    async def _weighing_for(self, db: AsyncSession, breeder: User, breeding_id: int,
                            weighing_id: uuid.UUID) -> WeighingRead:
        log = await self.litter_log(db, breeder, breeding_id)
        for w in log.weighings:
            if w.weighing_id == weighing_id:
                return w
        raise _not_found("Weighing")

    async def update_weighing(self, db: AsyncSession, breeder: User, breeding_id: int,
                              weighing_id: uuid.UUID, data: WeighingUpdate,
                              now: Optional[datetime] = None) -> WeighingRead:
        now = now or datetime.now(timezone.utc)
        await self._owned_breeding(db, breeder, breeding_id)
        entries = await self._entries(db, breeding_id=breeding_id, weighing_id=weighing_id)
        if not entries:
            raise _not_found("Weighing")
        _check_time(data.measured_at, now)
        for e in entries:
            e.measured_at = data.measured_at
        await db.commit()
        return await self._weighing_for(db, breeder, breeding_id, weighing_id)

    async def delete_weighing(self, db: AsyncSession, breeder: User, breeding_id: int,
                              weighing_id: uuid.UUID) -> None:
        await self._owned_breeding(db, breeder, breeding_id)
        entries = await self._entries(db, breeding_id=breeding_id, weighing_id=weighing_id)
        if not entries:
            raise _not_found("Weighing")
        for e in entries:
            await db.delete(e)
        await db.commit()

    async def update_entry(self, db: AsyncSession, breeder: User, entry_id: uuid.UUID,
                           data: WeightEntryUpdate) -> WeightEntryRead:
        entry = await self._owned_entry(db, breeder, entry_id)
        fields = data.model_fields_set
        weight = data.weight if "weight" in fields and data.weight is not None else Decimal(entry.weight)
        # One weighing, one unit: an entry is corrected in the unit its weighing was taken in
        if data.unit is not None and data.unit != entry.unit:
            raise _unprocessable(f"This weighing is recorded in {entry.unit}; enter the weight in {entry.unit}")
        _check_weight(weight, entry.unit)
        entry.weight = weight
        if "note" in fields:
            entry.note = _clean(data.note)
        await db.commit()
        history = await self.offspring_history(db, breeder, entry.offspring_id)
        return next(e for e in history.entries if e.id == entry_id)

    async def delete_entry(self, db: AsyncSession, breeder: User, entry_id: uuid.UUID) -> None:
        entry = await self._owned_entry(db, breeder, entry_id)
        await db.delete(entry)
        await db.commit()


offspring_weight_service = OffspringWeightService()
