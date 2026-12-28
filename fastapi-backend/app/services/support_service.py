"""
Support requests: "Contact support" conversations inside Messages.

A request is a message thread between the user and the "Breedly Support" system
account, plus a `support_requests` row holding its status. Support agents read
and answer these threads through the normal messages endpoints *as* the system
account, so users never see an agent's personal account.
"""
import secrets
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi_users.password import PasswordHelper
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import ColumnElement

from app.config import Settings
from app.metrics import SUPPORT_REQUESTS
from app.models.message import Message
from app.models.support_request import SUPPORT_NAME, SUPPORT_USER_ID, SupportRequest
from app.models.user import User
from app.schemas.support import SupportRequestCreate, SupportRequestRead, SupportStatus
from app.services.message_service import display_name, message_preview

settings = Settings()

SUPPORT_CONTEXT = "support"


def is_support_agent(user: User) -> bool:
    """Superusers, and verified accounts listed in SUPPORT_AGENT_EMAILS.

    The email must be verified, and is compared exactly: anyone can register an address
    they don't own, and "Owner@x.com" is a different account from "owner@x.com".
    list_agent_ids is the same rule in SQL.
    """
    return user.is_superuser or (
        user.is_verified and user.email in settings.get_support_agent_emails()
    )


def acting_id(user: User, message: Message) -> Optional[uuid.UUID]:
    """Which participant of the message's thread ``user`` is: themselves, Breedly
    Support (agents), or None. An agent's own request is seen as the requester."""
    participants = (message.sender_id, message.receiver_id)
    if user.id in participants:
        return user.id
    if SUPPORT_USER_ID in participants and is_support_agent(user):
        return SUPPORT_USER_ID
    return None


def visible_to(user: User) -> ColumnElement[bool]:
    """SQL filter: messages ``user`` may see (mirrors acting_id)."""
    own = or_(Message.sender_id == user.id, Message.receiver_id == user.id)
    if not is_support_agent(user):
        return own
    return or_(own, Message.sender_id == SUPPORT_USER_ID, Message.receiver_id == SUPPORT_USER_ID)


def received_by(user: User) -> ColumnElement[bool]:
    """SQL filter: messages addressed to ``user``, or to support when they are an agent."""
    if not is_support_agent(user):
        return Message.receiver_id == user.id
    return or_(
        Message.receiver_id == user.id,
        and_(Message.receiver_id == SUPPORT_USER_ID, Message.sender_id != user.id),
    )


class SupportService:
    async def _ensure_support_user(self, db: AsyncSession) -> None:
        """Create the system account on first use (idempotent, safe under concurrency).

        It is inactive with a random password and a random address on a reserved
        domain, so nobody can sign in as it, register its email or message it
        outside a support thread.
        """
        if await db.get(User, SUPPORT_USER_ID) is not None:
            return
        await db.execute(
            pg_insert(User).values(
                id=SUPPORT_USER_ID,
                email=f"support-{secrets.token_hex(8)}@system.invalid",
                hashed_password=PasswordHelper().hash(secrets.token_urlsafe(32)),
                name=SUPPORT_NAME,
                is_active=False,
                is_superuser=False,
                is_verified=False,
                is_breeder=False,
                account_type="pet_seeker",
            ).on_conflict_do_nothing(index_elements=["id"])
        )

    async def create_request(
        self, db: AsyncSession, user: User, data: SupportRequestCreate
    ) -> SupportRequest:
        """Store the request and its first message."""
        await self._ensure_support_user(db)
        now = datetime.now(timezone.utc)
        request = SupportRequest(
            id=uuid.uuid4(),
            request_number=f"BR-{now:%Y%m%d}-{secrets.token_hex(3).upper()}",
            user_id=user.id,
            user=user,
            thread_id=uuid.uuid4(),
            category=data.category,
            subject=data.subject,
            status="open",
            created_at=now,
            updated_at=now,
        )
        db.add(request)
        db.add(Message(
            sender_id=user.id,
            receiver_id=SUPPORT_USER_ID,
            thread_id=request.thread_id,
            content=data.message,
            context_type=SUPPORT_CONTEXT,
            context_id=request.id,
            is_read=False,
        ))
        await db.commit()
        SUPPORT_REQUESTS.inc()
        return request

    async def get_by_thread(self, db: AsyncSession, thread_id: uuid.UUID) -> Optional[SupportRequest]:
        return (await db.execute(
            select(SupportRequest).where(SupportRequest.thread_id == thread_id)
        )).scalar_one_or_none()

    async def sync_request(self, db: AsyncSession, message: Message) -> None:
        """Call before committing a message added to an existing thread.

        Bumps the support request; a message from the user reopens a closed one. Locks
        the row, so a reply racing with an agent's "close" still reopens it.
        """
        if message.context_type != SUPPORT_CONTEXT:
            return
        request = await self._lock(db, SupportRequest.thread_id == message.thread_id)
        if request is None:
            return
        if message.sender_id != SUPPORT_USER_ID:
            request.set_status("open")
        request.touch()

    async def _lock(self, db: AsyncSession, where: ColumnElement[bool]) -> Optional[SupportRequest]:
        """Current row, locked until commit."""
        return (await db.execute(
            select(SupportRequest).where(where)
            .with_for_update().execution_options(populate_existing=True)
        )).scalar_one_or_none()

    async def set_status(
        self, db: AsyncSession, request_id: uuid.UUID, status: SupportStatus
    ) -> Optional[SupportRequest]:
        request = await self._lock(db, SupportRequest.id == request_id)
        if request is not None:
            request.set_status(status)
            await db.commit()
        return request

    async def list_requests(
        self, db: AsyncSession, user: User, status: Optional[str], limit: int, offset: int
    ) -> tuple[list[SupportRequest], int]:
        """Agents see every request, everyone else their own. Latest activity first."""
        query = select(SupportRequest)
        if not is_support_agent(user):
            query = query.where(SupportRequest.user_id == user.id)
        if status:
            query = query.where(SupportRequest.status == status)
        total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
        rows = await db.execute(
            query.order_by(SupportRequest.updated_at.desc(), SupportRequest.id).limit(limit).offset(offset)
        )
        return list(rows.scalars().all()), total

    async def to_read(
        self, db: AsyncSession, viewer: User, requests: list[SupportRequest]
    ) -> list[SupportRequestRead]:
        """Add the last message and the viewer's unread count to each request."""
        thread_ids = [r.thread_id for r in requests]
        last_messages = {m.thread_id: m for m in (await db.execute(
            select(Message)
            .where(Message.thread_id.in_(thread_ids), Message.deleted_at.is_(None))
            .distinct(Message.thread_id)
            .order_by(Message.thread_id, Message.created_at.desc())
        )).scalars()}
        unread = dict((await db.execute(
            select(Message.thread_id, func.count())
            .where(Message.thread_id.in_(thread_ids), received_by(viewer), Message.is_read.is_(False))
            .group_by(Message.thread_id)
        )).tuples().all())

        result = []
        for r in requests:
            last = last_messages.get(r.thread_id)
            result.append(SupportRequestRead(
                id=r.id,
                request_number=r.request_number,
                conversation_id=r.thread_id,
                subject=r.subject,
                category=r.category,
                status=r.status,
                user_id=r.user_id,
                user_name=display_name(r.user),
                user_email=r.user.email,
                last_message=message_preview(last.content) if last else None,
                last_message_from_support=last is not None and last.sender_id == SUPPORT_USER_ID,
                unread_count=unread.get(r.thread_id, 0),
                created_at=r.created_at,
                updated_at=r.updated_at,
                closed_at=r.closed_at,
            ))
        return result

    async def list_agent_ids(self, db: AsyncSession) -> list[uuid.UUID]:
        """Active support agents (same rule as is_support_agent)."""
        rows = await db.execute(select(User.id).where(
            User.is_active.is_(True),
            or_(
                User.is_superuser.is_(True),
                and_(User.is_verified.is_(True),
                     User.email.in_(settings.get_support_agent_emails())),
            ),
        ))
        return list(rows.scalars().all())


support_service = SupportService()
