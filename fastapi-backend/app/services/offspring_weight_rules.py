"""
Pure (DB-free) rules for the litter weight log: unit conversion and the change
between one weighing and the previous one for the same offspring.

All comparisons happen in grams, so entries recorded in different units still
produce a meaningful delta.
"""
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Optional, Sequence

GRAMS_PER_UNIT: dict[str, Decimal] = {
    "g": Decimal("1"),
    "kg": Decimal("1000"),
    "oz": Decimal("28.349523125"),
    "lb": Decimal("453.59237"),
}
UNITS = tuple(GRAMS_PER_UNIT)

# Sanity cap: nothing in a litter weighs more than this (catches "kg" typed as "g" the other way round)
MAX_WEIGHT_GRAMS = Decimal("150000")


def to_grams(weight: Decimal, unit: str) -> Decimal:
    return Decimal(weight) * GRAMS_PER_UNIT[unit]


def from_grams(grams: Decimal, unit: str) -> Decimal:
    return Decimal(grams) / GRAMS_PER_UNIT[unit]


def _q(value: Decimal, places: str) -> float:
    return float(value.quantize(Decimal(places), rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class WeightPoint:
    """One stored measurement, as the rules need it."""
    id: object
    offspring_id: object
    weight: Decimal
    unit: str
    measured_at: datetime
    created_at: Optional[datetime] = None


@dataclass(frozen=True)
class WeightChange:
    weight_grams: float
    previous_entry_id: Optional[object]
    previous_weight_grams: Optional[float]
    previous_measured_at: Optional[datetime]
    delta: Optional[float]          # in the entry's own unit
    delta_grams: Optional[float]
    delta_percent: Optional[float]


def _sort_key(p: WeightPoint):
    # created_at, then id, break ties between two weighings at the same instant
    return (p.measured_at, p.created_at or datetime.min.replace(tzinfo=p.measured_at.tzinfo), str(p.id))


def change(current: WeightPoint, previous: Optional[WeightPoint]) -> WeightChange:
    grams = to_grams(current.weight, current.unit)
    if previous is None:
        return WeightChange(_q(grams, "0.1"), None, None, None, None, None, None)
    prev_grams = to_grams(previous.weight, previous.unit)
    delta_g = grams - prev_grams
    percent = (delta_g / prev_grams * 100) if prev_grams else None
    return WeightChange(
        weight_grams=_q(grams, "0.1"),
        previous_entry_id=previous.id,
        previous_weight_grams=_q(prev_grams, "0.1"),
        previous_measured_at=previous.measured_at,
        delta=_q(from_grams(delta_g, current.unit), "0.001"),
        delta_grams=_q(delta_g, "0.1"),
        delta_percent=_q(percent, "0.1") if percent is not None else None,
    )


def changes(points: Iterable[WeightPoint]) -> dict[object, WeightChange]:
    """Change for every point against the previous point of the same offspring, keyed by point id."""
    by_offspring: dict[object, list[WeightPoint]] = {}
    for p in points:
        by_offspring.setdefault(p.offspring_id, []).append(p)
    result: dict[object, WeightChange] = {}
    for series in by_offspring.values():
        previous: Optional[WeightPoint] = None
        for p in sorted(series, key=_sort_key):
            result[p.id] = change(p, previous)
            previous = p
    return result


def history(points: Sequence[WeightPoint]) -> list[WeightPoint]:
    """Oldest first."""
    return sorted(points, key=_sort_key)
