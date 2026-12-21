"""Schemas for the litter weight log (batch weighing of a litter's offspring)."""
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

WeightUnit = Literal["g", "kg", "oz", "lb"]
NOTE_MAX = 1000


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        raise ValueError("measured_at must include a time zone offset, e.g. 2026-12-20T09:30:00+03:00")
    return value


class WeightEntryWrite(BaseModel):
    offspring_id: uuid.UUID
    weight: Decimal = Field(..., gt=0, max_digits=10, decimal_places=3)
    note: Optional[str] = Field(None, max_length=NOTE_MAX)


class WeighingCreate(BaseModel):
    """Weights for several (usually all) offspring of one litter, taken together."""
    measured_at: Optional[datetime] = Field(None, description="Defaults to now")
    unit: WeightUnit = "g"
    entries: list[WeightEntryWrite] = Field(..., min_length=1, max_length=50)

    @field_validator("measured_at")
    @classmethod
    def _tz(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _aware(v)

    @model_validator(mode="after")
    def _unique_offspring(self) -> "WeighingCreate":
        ids = [e.offspring_id for e in self.entries]
        if len(ids) != len(set(ids)):
            raise ValueError("Each offspring can appear only once in a weighing")
        return self


class WeightEntryUpdate(BaseModel):
    """Correct one entry. Omitted fields stay as they are.

    The unit belongs to the whole weighing: ``unit`` may only repeat the entry's current unit.
    """
    weight: Optional[Decimal] = Field(None, gt=0, max_digits=10, decimal_places=3)
    unit: Optional[WeightUnit] = Field(None, description="Must equal the weighing's unit if sent")
    note: Optional[str] = Field(None, max_length=NOTE_MAX)


class WeighingUpdate(BaseModel):
    """Move a whole weighing (all its entries) to another time."""
    measured_at: datetime

    @field_validator("measured_at")
    @classmethod
    def _tz(cls, v: datetime) -> datetime:
        return _aware(v)


class WeightEntryRead(BaseModel):
    id: uuid.UUID
    weighing_id: uuid.UUID
    offspring_id: uuid.UUID
    offspring_name: Optional[str] = None
    weight: float
    unit: WeightUnit
    weight_grams: float
    measured_at: datetime
    note: Optional[str] = None
    previous_entry_id: Optional[uuid.UUID] = None
    previous_weight_grams: Optional[float] = None
    previous_measured_at: Optional[datetime] = None
    delta: Optional[float] = Field(None, description="Change since the previous entry, in this entry's unit")
    delta_grams: Optional[float] = None
    delta_percent: Optional[float] = None
    created_by_id: Optional[uuid.UUID] = None
    created_at: datetime


class WeighingRead(BaseModel):
    weighing_id: uuid.UUID
    breeding_id: int
    measured_at: datetime
    entries: list[WeightEntryRead]


class LitterOffspringWeight(BaseModel):
    offspring_id: uuid.UUID
    name: Optional[str] = None
    gender: str
    status: str
    date_of_birth: date
    latest: Optional[WeightEntryRead] = None


class LitterWeightLogRead(BaseModel):
    breeding_id: int
    offspring: list[LitterOffspringWeight]
    weighings: list[WeighingRead] = Field(..., description="Newest first")


class OffspringWeightHistoryRead(BaseModel):
    offspring_id: uuid.UUID
    breeding_id: int
    name: Optional[str] = None
    entries: list[WeightEntryRead] = Field(..., description="Oldest first")
