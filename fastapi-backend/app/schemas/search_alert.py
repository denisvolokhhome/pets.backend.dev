"""Schemas for saved search alerts."""
import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class SearchAlertCreate(BaseModel):
    """The criteria of the pet search (GET /api/search/offsprings) to watch."""
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    radius: int = Field(..., gt=0, le=100, description="Search radius in miles")
    zip_code: Optional[str] = Field(None, pattern=r"^\d{5}$", description="ZIP the search was made from")
    location_label: Optional[str] = Field(None, max_length=120, description="e.g. 'Gaithersburg, MD'")
    breed_id: Optional[int] = None
    animal_kind: Optional[Literal["dog", "cat"]] = None


class SearchAlertRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    latitude: float
    longitude: float
    radius: int
    zip_code: Optional[str]
    location_label: Optional[str]
    breed_id: Optional[int]
    breed_name: Optional[str]
    animal_kind: Optional[str]
    description: str
    is_active: bool
    created_at: datetime
    last_notified_at: Optional[datetime]


class SearchAlertListResponse(BaseModel):
    alerts: list[SearchAlertRead]
    limit: int


class SearchAlertUnsubscribeResponse(BaseModel):
    unsubscribed: bool
    description: Optional[str] = None
