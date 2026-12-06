"""Instant mobile switch: QR code on desktop → phone signed in as the same user."""
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.dependencies import current_active_user, optional_current_user
from app.models.user import User
from app.schemas.mobile_signin import (
    CodeBody,
    CodeCreate,
    CodeCreated,
    CodePreview,
    CodeStatus,
    Redeemed,
)
from app.services.mobile_signin_service import mobile_signin_service

router = APIRouter(prefix="/api/auth/mobile-signin", tags=["auth"])


@router.post("/codes", response_model=CodeCreated, status_code=201)
async def create_code(data: CodeCreate, db: AsyncSession = Depends(get_async_session),
                      user: User = Depends(current_active_user)):
    return await mobile_signin_service.create(db, user, data.target_path)


@router.get("/codes/{code_id}/status", response_model=CodeStatus)
async def code_status(code_id: uuid.UUID, db: AsyncSession = Depends(get_async_session),
                      user: User = Depends(current_active_user)):
    """Polled by the desktop popup (owner only)."""
    return CodeStatus(status=await mobile_signin_service.status_of(db, user, code_id))


@router.post("/preview", response_model=CodePreview)
async def preview_code(data: CodeBody, request: Request, db: AsyncSession = Depends(get_async_session),
                       current: Optional[User] = Depends(optional_current_user)):
    """Phone: whose code is this? Doesn't use it up (unless already signed in as that user)."""
    return await mobile_signin_service.preview(db, request, data.code, current)


@router.post("/redeem", response_model=Redeemed)
async def redeem_code(data: CodeBody, request: Request, db: AsyncSession = Depends(get_async_session)):
    """Phone tapped Continue: spend the code, get a normal session token."""
    return await mobile_signin_service.redeem(db, request, data.code)
