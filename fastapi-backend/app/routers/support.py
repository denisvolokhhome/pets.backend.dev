"""Contact support routes (docs/api-contract-support.md)."""
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.dependencies import current_active_user
from app.middleware.rate_limiter import rate_limiter
from app.models.support_request import SupportRequest
from app.models.user import User
from app.schemas.support import (
    CATEGORY_LABELS,
    LegacySupportRequestCreate,
    LegacySupportResponse,
    SupportMe,
    SupportRequestCreate,
    SupportRequestListResponse,
    SupportRequestRead,
    SupportRequestStatusUpdate,
    SupportStatus,
)
from app.services.message_service import reject_card_spoofing
from app.services.support_email import send_support_emails
from app.services.support_service import SUPPORT_USER_ID, is_support_agent, support_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/support", tags=["support"])

MAX_REQUESTS_PER_HOUR = 5


def require_support_agent(user: User = Depends(current_active_user)) -> User:
    if not is_support_agent(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Support agent access required")
    return user


async def _submit(
    data: SupportRequestCreate, user: User, session: AsyncSession, background: BackgroundTasks
) -> SupportRequest:
    reject_card_spoofing(data.message)
    await rate_limiter.check_rate_limit(
        f"support_request:{user.id}", max_requests=MAX_REQUESTS_PER_HOUR, window_seconds=3600
    )
    request = await support_service.create_request(session, user, data)
    background.add_task(send_support_emails, request, user, data.message)
    logger.info("Support request %s submitted by user %s", request.request_number, user.id)
    return request


@router.get("/categories")
async def get_categories():
    """Return available support request categories."""
    return [{"value": k, "label": v} for k, v in CATEGORY_LABELS.items()]


@router.get("/me", response_model=SupportMe)
async def get_support_role(user: User = Depends(current_active_user)) -> SupportMe:
    """Whether the current user acts as Breedly Support, and the support account's id."""
    return SupportMe(is_support_agent=is_support_agent(user), support_user_id=SUPPORT_USER_ID)


@router.post("/requests", response_model=SupportRequestRead, status_code=status.HTTP_201_CREATED)
async def create_support_request(
    data: SupportRequestCreate,
    background: BackgroundTasks,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> SupportRequestRead:
    """Open a support conversation in Messages and email it to support."""
    request = await _submit(data, user, session, background)
    [result] = await support_service.to_read(session, user, [request])
    # FastAPI closes the session only after background tasks: end the read transaction
    # now, so a slow SMTP server doesn't hold a database connection.
    await session.commit()
    return result


@router.get("/requests", response_model=SupportRequestListResponse)
async def list_support_requests(
    status_filter: Optional[SupportStatus] = Query(None, alias="status"),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> SupportRequestListResponse:
    """Support agents: all requests. Everyone else: their own. Latest activity first."""
    requests, total = await support_service.list_requests(session, user, status_filter, limit, skip)
    return SupportRequestListResponse(
        requests=await support_service.to_read(session, user, requests),
        total=total, limit=limit, offset=skip,
    )


@router.patch("/requests/{request_id}", response_model=SupportRequestRead)
async def update_support_request(
    request_id: uuid.UUID,
    data: SupportRequestStatusUpdate,
    agent: User = Depends(require_support_agent),
    session: AsyncSession = Depends(get_async_session),
) -> SupportRequestRead:
    """Close or reopen a request (support agents only)."""
    request = await support_service.set_status(session, request_id, data.status)
    if request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Support request not found")
    logger.info("Support request %s set to %s by %s", request.request_number, data.status, agent.id)
    return (await support_service.to_read(session, agent, [request]))[0]


@router.post("/request", response_model=LegacySupportResponse)
async def submit_support_request(
    data: LegacySupportRequestCreate,
    background: BackgroundTasks,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> LegacySupportResponse:
    """Older form of POST /requests, kept for the current frontend. Same behaviour."""
    request = await _submit(data, user, session, background)
    return LegacySupportResponse(
        request_number=request.request_number,
        message="Your support request has been submitted. Check your email for confirmation.",
    )
