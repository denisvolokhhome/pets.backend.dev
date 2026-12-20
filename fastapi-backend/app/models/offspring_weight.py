"""One weight measurement of one offspring (the litter weight log)."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.offspring import Offspring


class OffspringWeight(Base):
    """
    A weight entry. Entries saved together in one batch share a ``weighing_id``:
    that is one "weighing" of the litter. ``breeding_id`` is copied from the
    offspring so the whole litter's log reads with one indexed query.
    """
    __tablename__ = "offspring_weights"
    __table_args__ = (
        CheckConstraint("weight > 0", name="ck_offspring_weights_positive"),
        CheckConstraint("unit IN ('g', 'kg', 'oz', 'lb')", name="ck_offspring_weights_unit"),
        UniqueConstraint("weighing_id", "offspring_id", name="uq_offspring_weights_weighing_offspring"),
        Index("ix_offspring_weights_offspring_measured", "offspring_id", "measured_at"),
        Index("ix_offspring_weights_breeding_measured", "breeding_id", "measured_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    offspring_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("offsprings.id", ondelete="CASCADE"), nullable=False
    )
    breeding_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("breedings.id", ondelete="CASCADE"), nullable=False
    )
    weighing_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    weight: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    unit: Mapped[str] = mapped_column(String(2), nullable=False)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    offspring: Mapped["Offspring"] = relationship("Offspring")

    def __repr__(self) -> str:
        return f"<OffspringWeight(offspring_id={self.offspring_id}, weight={self.weight}{self.unit})>"
