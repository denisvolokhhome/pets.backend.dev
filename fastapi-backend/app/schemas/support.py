"""Schemas for support requests (docs/api-contract-support.md)."""
from datetime import datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

CATEGORY_LABELS = {
    "account_conversion": "Account Conversion",
    "account_issue": "Account Issue",
    "billing": "Billing",
    "bug_report": "Bug Report",
    "feature_request": "Feature Request",
    "verification": "Verification",
    "other": "Other",
}

SupportStatus = Literal["open", "closed"]


class SupportRequestCreate(BaseModel):
    """Contact support form."""
    model_config = ConfigDict(str_strip_whitespace=True)

    subject: Optional[str] = Field(None, max_length=200)
    category: Optional[str] = None
    message: str = Field(..., min_length=10, max_length=5000)

    @field_validator("subject", "message", mode="before")
    @classmethod
    def drop_nul(cls, v: object) -> object:
        """PostgreSQL can't store NUL characters."""
        return v.replace("\x00", "") if isinstance(v, str) else v

    @field_validator("subject", "category")
    @classmethod
    def blank_is_none(cls, v: Optional[str]) -> Optional[str]:
        return v or None

    @field_validator("category")
    @classmethod
    def known_category(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in CATEGORY_LABELS:
            raise ValueError(f"Invalid category. Must be one of: {', '.join(CATEGORY_LABELS)}")
        return v


class LegacySupportRequestCreate(SupportRequestCreate):
    """Body of POST /api/support/request: category and subject are required."""
    subject: str = Field(..., min_length=3, max_length=200)
    category: str = Field(..., min_length=1)


class LegacySupportResponse(BaseModel):
    request_number: str
    message: str


class SupportRequestStatusUpdate(BaseModel):
    status: SupportStatus


class SupportRequestBrief(BaseModel):
    """Support request a message thread belongs to."""
    id: UUID
    request_number: str
    subject: Optional[str] = None
    category: Optional[str] = None
    status: SupportStatus

    model_config = ConfigDict(from_attributes=True)


class SupportRequestRead(SupportRequestBrief):
    conversation_id: UUID  # thread_id in the messages API
    user_id: UUID
    user_name: str
    user_email: str
    last_message: Optional[str] = None  # preview
    last_message_from_support: bool = False
    unread_count: int = 0
    created_at: datetime
    updated_at: datetime
    closed_at: Optional[datetime] = None


class SupportRequestListResponse(BaseModel):
    requests: list[SupportRequestRead]
    total: int
    limit: int
    offset: int


class SupportMe(BaseModel):
    is_support_agent: bool
    support_user_id: UUID
