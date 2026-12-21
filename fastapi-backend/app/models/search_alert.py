"""
Saved search alerts ("Notify me when pets are available").

A pet seeker saves the criteria of a pet search that came back empty; a
background sweep (`services/search_alert_service.py`) emails them a digest of
offspring that were listed after the alert was created. `SearchAlertDelivery`
records which offspring each user has already been told about, so a user hears
about a given pet once even if several of their alerts match it.
"""
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SearchAlert(Base):
    __tablename__ = "search_alerts"
    __table_args__ = (
        CheckConstraint("radius_miles > 0 AND radius_miles <= 100", name="ck_search_alerts_radius"),
        CheckConstraint("animal_kind IS NULL OR animal_kind IN ('dog', 'cat')", name="ck_search_alerts_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # Search criteria, as sent to GET /api/search/offsprings
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    radius_miles: Mapped[int] = mapped_column(Integer, nullable=False)
    zip_code: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    location_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    breed_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("breeds.id", ondelete="CASCADE"), nullable=True
    )
    animal_kind: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    # Set in Python (not server_default) so it compares with offspring.listed_at, also set in Python.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    last_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    unsubscribed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    breed = relationship("Breed", lazy="selectin")


class SearchAlertDelivery(Base):
    """One row per (user, offspring) the user has been emailed about."""
    __tablename__ = "search_alert_deliveries"
    __table_args__ = (
        UniqueConstraint("user_id", "offspring_id", name="uq_search_alert_deliveries_user_offspring"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    offspring_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("offsprings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    alert_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("search_alerts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
