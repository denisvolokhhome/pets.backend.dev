"""
Instant mobile switch: a signed-in desktop user shows a QR code; scanning it on a phone
and tapping Continue signs the phone in as the same user.

- Codes are 32 random bytes, stored only as SHA-256, valid for CODE_TTL, single use.
- Creating a code cancels the user's previous unused codes.
- Redemption is one conditional UPDATE (unused + unexpired), so two scans can't both win.
- The session handed to the phone is a normal JWT from the same auth backend as a
  password sign-in, returned in the response body (never in a URL).
"""
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException, Request, status
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.middleware.rate_limiter import client_ip, hash_ip, rate_limiter
from app.models.mobile_signin_token import MobileSigninToken
from app.models.user import User
from app.schemas.mobile_signin import CodeCreated, CodePreview, MobileSigninStatus, Redeemed
from app.services.mobile_signin_rules import (
    code_hash,
    display_name,
    mask_email,
    safe_target,
    signin_url,
)

settings = Settings()

CODE_TTL = timedelta(minutes=2)
RECORD_RETENTION = timedelta(days=7)
CREATE_LIMIT = (30, 600)            # codes per account per 10 minutes (auto refresh uses 5; reopen/tab return reuse a live code)
REDEEM_FAILURE_LIMIT = (20, 900)    # failed lookups/redemptions per IP per 15 minutes

INVALID = "This code isn't valid. Generate a new one on your computer."
EXPIRED = "This code has expired or was already used. Generate a new one on your computer."
INACTIVE = "This account is deactivated."
TOO_MANY = "Too many attempts. Please wait 15 minutes and try again."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _invalid() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=INVALID)


def _expired() -> HTTPException:
    return HTTPException(status_code=status.HTTP_410_GONE, detail=EXPIRED)


def _inactive() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=INACTIVE)


class MobileSigninService:

    async def create(self, db: AsyncSession, user: User, target_path: Optional[str]) -> CodeCreated:
        """`user` comes from current_active_user, so the account is known to be active."""
        await rate_limiter.check_rate_limit(f"mobile_signin_create:{user.id}", *CREATE_LIMIT)
        now = _now()
        # Housekeeping: old rows go after a week; a new code cancels the previous unused ones
        await db.execute(delete(MobileSigninToken).where(MobileSigninToken.created_at < now - RECORD_RETENTION))
        await db.execute(
            update(MobileSigninToken)
            .where(MobileSigninToken.user_id == user.id, MobileSigninToken.used_at.is_(None),
                   MobileSigninToken.expires_at > now)
            .values(expires_at=now)
        )
        code = secrets.token_urlsafe(32)
        row = MobileSigninToken(user_id=user.id, token_hash=code_hash(code), target_path=safe_target(target_path),
                                expires_at=now + CODE_TTL)
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return CodeCreated(id=row.id, url=signin_url(settings.frontend_url, code), expires_at=row.expires_at,
                           expires_in=int(CODE_TTL.total_seconds()))

    async def _check_failure_limit(self, request: Request) -> str:
        """429 once this IP has too many failed attempts; returns the key to record failures under."""
        key = f"mobile_signin_fail:{client_ip(request)}"
        await rate_limiter.ensure_below(key, *REDEEM_FAILURE_LIMIT, TOO_MANY)
        return key

    async def _find(self, db: AsyncSession, code: str) -> Optional[MobileSigninToken]:
        return (await db.execute(
            select(MobileSigninToken).where(MobileSigninToken.token_hash == code_hash(code))
        )).scalar_one_or_none()

    async def preview(self, db: AsyncSession, request: Request, code: str,
                      current: Optional[User]) -> CodePreview:
        """Who the code belongs to (name + masked email only). Same account → acknowledged, code kept."""
        failure_key = await self._check_failure_limit(request)
        row = await self._find(db, code)
        if row is None or row.used_at is not None or row.expires_at <= _now():
            await rate_limiter.record(failure_key)
            raise _invalid() if row is None else _expired()
        owner = await db.get(User, row.user_id)
        if owner is None or not owner.is_active:
            raise _inactive()
        same = current is not None and current.id == owner.id
        if same:
            row.acknowledged_at = _now()
            await db.commit()
        return CodePreview(display_name=display_name(owner), masked_email=mask_email(owner.email),
                           same_account=same, target_path=row.target_path if same else None)

    async def redeem(self, db: AsyncSession, request: Request, code: str) -> Redeemed:
        failure_key = await self._check_failure_limit(request)
        now = _now()
        # Single statement = the lock: a second concurrent redeem updates nothing
        result = await db.execute(
            update(MobileSigninToken)
            .where(MobileSigninToken.token_hash == code_hash(code),
                   MobileSigninToken.used_at.is_(None), MobileSigninToken.expires_at > now)
            .values(used_at=now, used_ip_hash=hash_ip(client_ip(request)),
                    used_user_agent=(request.headers.get("user-agent") or "")[:255] or None)
            .returning(MobileSigninToken.user_id, MobileSigninToken.target_path)
            .execution_options(synchronize_session=False)
        )
        spent = result.first()
        if spent is None:  # nothing was updated, so there's nothing to roll back
            await rate_limiter.record(failure_key)
            raise _expired() if await self._find(db, code) else _invalid()
        await db.commit()  # the code is spent either way
        owner = await db.get(User, spent.user_id)
        if owner is None or not owner.is_active:
            raise _inactive()
        from app.dependencies import get_jwt_strategy
        token = await get_jwt_strategy().write_token(owner)
        return Redeemed(access_token=token, target_path=spent.target_path)

    async def status_of(self, db: AsyncSession, user: User, code_id: uuid.UUID) -> MobileSigninStatus:
        row = await db.get(MobileSigninToken, code_id)
        if row is None or row.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Code not found")
        if row.used_at is not None:
            return "used"
        if row.acknowledged_at is not None:
            return "already_signed_in"
        if row.expires_at <= _now():
            return "expired"
        return "pending"


mobile_signin_service = MobileSigninService()
