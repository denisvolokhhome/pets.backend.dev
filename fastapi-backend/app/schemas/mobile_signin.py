"""Schemas for the instant mobile switch (QR code on desktop → phone signed in)."""
import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

MobileSigninStatus = Literal["pending", "used", "already_signed_in", "expired"]


class CodeCreate(BaseModel):
    # Longer or odd paths are accepted but fall back to the dashboard (see mobile_signin_rules.safe_target)
    target_path: Optional[str] = Field(None, max_length=2000)


class CodeCreated(BaseModel):
    id: uuid.UUID
    url: str          # what the QR encodes; the code is in the #fragment, never sent to a server
    expires_at: datetime
    expires_in: int


class CodeBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=200)


class CodePreview(BaseModel):
    display_name: str
    masked_email: str
    same_account: bool
    target_path: Optional[str] = None


class Redeemed(BaseModel):
    access_token: str
    token_type: str = "bearer"
    target_path: str


class CodeStatus(BaseModel):
    status: MobileSigninStatus
