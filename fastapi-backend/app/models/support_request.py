"""
Support request: status and metadata of a "Contact support" conversation.

The conversation itself lives in `messages` (thread_id, context_type="support",
context_id=support_requests.id) between the user and the "Breedly Support"
system account, see `services/support_service.py`.
"""
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

if TYPE_CHECKING:
    from app.models.user import User

# The "Breedly Support" system account (a users row, created by support_service)
SUPPORT_USER_ID = uuid.UUID("b4eed175-0000-4000-8000-000000000001")
SUPPORT_NAME = "Breedly Support"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SupportRequest(Base):
    __tablename__ = "support_requests"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'closed')", name="ck_support_requests_status"),
        Index("ix_support_requests_status_updated_at", "status", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    request_number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    thread_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    category: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    subject: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="open", server_default="open")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    # Last message or status change
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship("User", lazy="selectin")

    def set_status(self, status: str) -> None:
        """Change the status and stamp updated_at / closed_at. No-op when unchanged."""
        if self.status == status:
            return
        self.status = status
        self.updated_at = _utcnow()
        self.closed_at = self.updated_at if status == "closed" else None

    def touch(self) -> None:
        self.updated_at = _utcnow()
