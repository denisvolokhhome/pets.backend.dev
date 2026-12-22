"""
Saved search alerts ("Notify me when pets are available").

Only pet seeker accounts can save alerts. The unsubscribe endpoint takes the
signed token from the alert email and needs no login; it stays available when
ENABLE_SEARCH_ALERTS is off so links in emails already sent keep working.
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database import get_async_session
from app.dependencies import current_active_user
from app.models.user import User
from app.schemas.search_alert import (
    SearchAlertCreate,
    SearchAlertListResponse,
    SearchAlertRead,
    SearchAlertUnsubscribeResponse,
)
from app.services import search_alert_rules as rules
from app.services.search_alert_service import describe, is_pet_seeker, search_alert_service, to_read

settings = Settings()

router = APIRouter(prefix="/api/search-alerts", tags=["search-alerts"])


def require_search_alerts_enabled() -> None:
    """404 while ENABLE_SEARCH_ALERTS is off."""
    if not settings.enable_search_alerts:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def require_pet_seeker_account(user: User = Depends(current_active_user)) -> User:
    """403 unless the account is a pet seeker."""
    if not is_pet_seeker(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="PET_SEEKER_REQUIRED")
    return user


_enabled = [Depends(require_search_alerts_enabled)]


@router.get("", response_model=SearchAlertListResponse, dependencies=_enabled)
async def list_alerts(
    user: User = Depends(require_pet_seeker_account),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    """The current user's active alerts, newest first."""
    alerts = await search_alert_service.list_alerts(session, user)
    return {"alerts": [to_read(a) for a in alerts], "limit": rules.MAX_ACTIVE_ALERTS_PER_USER}


@router.post("", response_model=SearchAlertRead, status_code=status.HTTP_201_CREATED, dependencies=_enabled)
async def create_alert(
    data: SearchAlertCreate,
    response: Response,
    user: User = Depends(require_pet_seeker_account),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    """Save the search. 201 when created; 200 with the existing alert if the same search is already saved."""
    alert, created = await search_alert_service.create_alert(session, user, data)
    if not created:
        response.status_code = status.HTTP_200_OK
    return to_read(alert)


@router.delete("/{alert_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=_enabled)
async def delete_alert(
    alert_id: uuid.UUID,
    user: User = Depends(require_pet_seeker_account),
    session: AsyncSession = Depends(get_async_session),
) -> Response:
    await search_alert_service.delete_alert(session, user, alert_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/unsubscribe", response_model=SearchAlertUnsubscribeResponse)
async def unsubscribe(
    token: str = Query(..., max_length=200),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    """
    Cancel an alert from its email link, without logging in. Also the target of
    the email's RFC 8058 one-click List-Unsubscribe POST. Idempotent; 404 for an
    invalid token or a deleted alert.
    """
    alert = await search_alert_service.unsubscribe(session, token)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Search alert not found")
    return {"unsubscribed": True, "description": describe(alert)}
