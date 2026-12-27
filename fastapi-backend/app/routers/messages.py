"""
Messages router for breeder-user communication.

This module provides endpoints for anonymous users to contact breeders
and for breeders to manage their messages.
"""
import logging
import uuid
from datetime import datetime
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.dependencies import current_active_user
from app.models.message import Message
from app.models.user import User
from app.models.offspring import Offspring
from app.schemas.notification import NotificationCreate
from app.services.message_service import message_preview
from app.services.support_service import (
    SUPPORT_CONTEXT,
    SUPPORT_USER_ID,
    acting_id,
    received_by,
    support_service,
    visible_to,
)
from app.services.notification_service import notification_service
from app.services.notification_preference_service import notification_preference_service
from app.schemas.message import (
    MessageCreate,
    MessageResponse,
    MessageListItem,
    MessageListResponse,
    MessageUpdate,
    MessageResponseCreate,
    UnreadCountResponse,
    MessageSendResponse,
    OffspringMessageCreate,
    ThreadMessageResponse,
    ThreadResponse,
)

logger = logging.getLogger(__name__)


router = APIRouter(
    prefix="/api/messages",
    tags=["messages"],
    responses={
        404: {"description": "Message not found"},
    }
)


# ── Direct message endpoint (authenticated users only) ────────────────────────

from pydantic import BaseModel, Field


class DirectMessageCreate(BaseModel):
    receiver_id: UUID
    message: str = Field(..., min_length=1, max_length=2000)
    # Continue an existing conversation; without it the existing direct thread
    # between the two users is reused (or a new one is started).
    thread_id: Optional[UUID] = None


def display_name(user: Optional[User]) -> str:
    """Public name for a user. Never falls back to the email address (PII)."""
    if user is None:
        return "Unknown"
    return user.name or getattr(user, "breedery_name", None) or "Breedly user"


async def get_thread_for_participant(
    session: AsyncSession, thread_id: UUID, user: User
) -> Message:
    """Return the thread's first message if ``user`` is one of its two participants.

    Participants are fixed by the thread's first message. Later messages can't
    widen access, so a stranger who learns a thread id can neither read it nor
    post into it. Raises 404 otherwise (don't reveal that the thread exists).

    Strictly personal: support agents reach support threads through
    get_thread_as_member instead.
    """
    first, me = await get_thread_as_member(session, thread_id, user)
    if me != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found or access denied",
        )
    return first


async def get_thread_as_member(
    session: AsyncSession, thread_id: UUID, user: User
) -> tuple[Message, UUID]:
    """The thread's first message and the participant ``user`` acts as: themselves,
    or Breedly Support when a support agent opens a support thread. 404 otherwise."""
    first = (await session.execute(
        select(Message).where(Message.thread_id == thread_id)
        .order_by(Message.created_at.asc()).limit(1)
    )).scalar_one_or_none()
    me = acting_id(user, first) if first is not None else None
    if me is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found or access denied",
        )
    return first, me


def other_participant(first: Message, me: UUID) -> UUID:
    return first.receiver_id if first.sender_id == me else first.sender_id


def reject_card_spoofing(content: str) -> None:
    """Typed cards (location/documents) are created by the server only; users can't fake them."""
    import json
    try:
        parsed = json.loads(content)
    except (ValueError, TypeError):
        return
    if isinstance(parsed, dict) and "__type" in parsed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Message content is not allowed",
        )


async def notify_new_message(
    session: AsyncSession, receiver_id: UUID, title: str, text: str, message_id: UUID
) -> None:
    """Best effort: the message is already committed, so a notification failure
    must not turn into a 500 (the client would retry and send a duplicate).

    A message to Breedly Support notifies the support agents."""
    if receiver_id == SUPPORT_USER_ID:
        try:
            message = await session.get(Message, message_id)
            agent_ids = await support_service.list_agent_ids(session)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Failed to notify support agents about message {message_id}: {e}")
            return
        for agent_id in agent_ids:
            if message is None or agent_id != message.sender_id:
                await notify_new_message(session, agent_id, title, text, message_id)
        return
    try:
        if await notification_preference_service.should_send_notification(
            db=session, user_id=receiver_id, notification_type="message_received"
        ):
            await notification_service.create_notification(
                session,
                NotificationCreate(
                    user_id=receiver_id,
                    type="message_received",
                    title=title,
                    message=text,
                    related_id=message_id,
                    related_type="message",
                ),
            )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Failed to send notification for message {message_id}: {e}")


@router.post("/direct", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def send_direct_message(
    message_data: DirectMessageCreate,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Message:
    """
    Send a direct (non-offspring) message.

    - With ``thread_id``: reply in that conversation. The sender must be one of
      its participants; the receiver is always the other participant.
      Support conversations work the same way: support agents post as Breedly
      Support, and a message from the user reopens a closed request.
    - Without it: reuse the existing direct conversation between the two users,
      or start one. New conversations can only be started with a breeder (or a
      service provider while ENABLE_SERVICE_PROVIDERS is on), so this can't be
      used to message/email arbitrary accounts.
    """
    reject_card_spoofing(message_data.message)

    sender_id = user.id
    context_type = context_id = None
    if message_data.thread_id:
        first, sender_id = await get_thread_as_member(session, message_data.thread_id, user)
        if first.context_type not in (None, SUPPORT_CONTEXT):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Use the offspring messaging endpoint for this conversation",
            )
        thread_id = message_data.thread_id
        receiver_id = other_participant(first, sender_id)
        context_type, context_id = first.context_type, first.context_id
    else:
        receiver_id = message_data.receiver_id
        if receiver_id == user.id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot send a message to yourself")
        receiver = (await session.execute(
            select(User).where(User.id == receiver_id, User.is_active == True)  # noqa: E712
        )).scalar_one_or_none()
        if receiver is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found")

        existing = (await session.execute(
            select(Message.thread_id).where(
                Message.context_type.is_(None),
                ((Message.sender_id == user.id) & (Message.receiver_id == receiver_id))
                | ((Message.sender_id == receiver_id) & (Message.receiver_id == user.id)),
            ).order_by(Message.created_at.asc()).limit(1)
        )).scalar_one_or_none()
        if existing is not None:
            thread_id = existing
        else:
            from app.dependencies import settings as app_settings
            can_start = receiver.is_breeder or (
                app_settings.enable_service_providers
                and receiver.account_type == "service"
            )
            if not can_start:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found")
            thread_id = uuid.uuid4()

    message = Message(
        sender_id=sender_id,
        receiver_id=receiver_id,
        thread_id=thread_id,
        content=message_data.message,
        context_type=context_type,
        context_id=context_id,
        is_read=False,
    )
    session.add(message)
    await support_service.register_message(session, message)
    await session.commit()
    await session.refresh(message)

    await notify_new_message(
        session, receiver_id, "New message",
        f"You have a new message from {display_name(message.sender)}", message.id,
    )

    logger.info(f"Direct message {message.id} sent from {sender_id} (user {user.id}) to {receiver_id} in thread {thread_id}")
    return message


# DEPRECATED: This endpoint is for anonymous messaging which is not supported in the new Message model
# The new model requires authenticated users (sender_id must be a valid user UUID)
# If anonymous messaging is needed, consider creating a separate AnonymousMessage model
# or using a system user account for anonymous messages

# @router.post("/send", response_model=MessageSendResponse, status_code=status.HTTP_201_CREATED)
# async def send_message(
#     message_data: MessageCreate,
#     session: AsyncSession = Depends(get_async_session),
# ) -> MessageSendResponse:
#     """
#     Send a message to a breeder (public endpoint - no authentication required).
#     DEPRECATED - Use /offspring/{offspring_id} endpoint with authentication instead.
#     """
#     pass


@router.get("/", response_model=MessageListResponse)
async def list_messages(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
    status_filter: Optional[str] = Query(
        "all",
        description="Filter by status: 'all', 'read', or 'unread'",
        alias="status"
    ),
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(20, ge=1, le=100, description="Maximum number of records to return"),
    sort: str = Query("newest", description="Sort order: 'newest' or 'oldest'"),
) -> MessageListResponse:
    """
    List all messages for the authenticated user.
    
    Returns paginated list of messages with filtering and sorting options.
    - Shows messages where user is either sender or receiver
    - Support agents also see the messages of all support conversations
    
    **Query Parameters:**
    - status: Filter by read status ('all', 'read', 'unread')
    - skip: Number of records to skip (pagination)
    - limit: Maximum number of records to return (1-100)
    - sort: Sort order ('newest' or 'oldest')
    
    **Returns:** Paginated list of messages with total count and unread count
    """
    # Build base query - user sees messages they sent or received
    query = select(Message).where(visible_to(user))
    
    # Apply status filter
    if status_filter == "read":
        query = query.where(Message.is_read == True)
    elif status_filter == "unread":
        # Your own sent-but-unopened messages aren't "unread" for you
        query = query.where(Message.is_read == False, received_by(user))
    # 'all' means no filter
    
    # Apply sorting
    if sort == "oldest":
        query = query.order_by(Message.created_at.asc())
    else:  # newest (default)
        query = query.order_by(Message.created_at.desc())
    
    # Get total count before pagination
    count_query = select(func.count()).select_from(query.subquery())
    total_result = await session.execute(count_query)
    total = total_result.scalar()
    
    # Get unread count - messages received by user that are unread
    unread_query = select(func.count()).where(
        received_by(user),
        Message.is_read == False
    )
    unread_result = await session.execute(unread_query)
    unread_count = unread_result.scalar()
    
    # Apply pagination
    query = query.offset(skip).limit(limit)
    
    # Execute query
    result = await session.execute(query)
    messages = result.scalars().all()
    
    # Build response with message previews
    message_items = []
    for msg in messages:
        content_preview = message_preview(msg.content)

        # Get sender info
        sender_name = display_name(msg.sender)
        
        # Get receiver info
        receiver_name = display_name(msg.receiver)
        
        message_items.append(MessageListItem(
            id=msg.id,
            sender_id=msg.sender_id,
            receiver_id=msg.receiver_id,
            thread_id=msg.thread_id,
            content_preview=content_preview,
            context_type=msg.context_type,
            context_id=msg.context_id,
            is_read=msg.is_read,
            created_at=msg.created_at,
            sender_name=sender_name,
            receiver_name=receiver_name,
            is_mine=msg.sender_id == acting_id(user, msg),
        ))
    
    return MessageListResponse(
        messages=message_items,
        total=total,
        unread_count=unread_count,
        limit=limit,
        offset=skip,
    )


@router.get("/unread-count", response_model=UnreadCountResponse)
async def get_unread_count(
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> UnreadCountResponse:
    """
    Get count of unread messages for the authenticated user.
    
    This endpoint is useful for displaying notification badges in the UI.
    Can be polled periodically to update the notification count.
    
    **Returns:** Count of unread messages where user is the receiver
    """
    query = select(func.count()).where(
        received_by(user),
        Message.is_read == False
    )
    result = await session.execute(query)
    unread_count = result.scalar()
    
    return UnreadCountResponse(unread_count=unread_count)


@router.get("/{message_id}", response_model=MessageResponse)
async def get_message(
    message_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Message:
    """
    Get a single message by ID.
    
    The message must belong to the authenticated user (either as sender or receiver).
    This endpoint does NOT automatically mark the message as read.
    Use the PATCH /messages/{message_id}/read endpoint to mark as read.
    
    **Returns:** Full message details
    """
    # Allow access if user is the sender OR the receiver (or a support agent)
    query = select(Message).where(Message.id == message_id, visible_to(user))
    result = await session.execute(query)
    message = result.scalar_one_or_none()
    
    if message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found"
        )
    
    return message


@router.patch("/{message_id}/read", response_model=MessageResponse)
async def mark_message_as_read(
    message_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Message:
    """
    Mark a message as read.
    
    The message must belong to the authenticated user (either as sender or receiver).
    This endpoint is idempotent - marking an already-read message as read has no effect.
    
    **Returns:** Updated message with is_read=True
    """
    # Allow access if user is the sender OR the receiver (or a support agent)
    query = select(Message).where(Message.id == message_id, visible_to(user))
    result = await session.execute(query)
    message = result.scalar_one_or_none()
    
    if message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found"
        )
    
    # Mark as read using the model method
    message.mark_as_read()
    
    await session.commit()
    await session.refresh(message)
    
    logger.info(f"Message {message_id} marked as read by user {user.id}")
    
    return message


@router.post("/{message_id}/respond", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def respond_to_message(
    message_id: UUID,
    response_data: MessageResponseCreate,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Message:
    """
    Respond to a message by creating a new message in the same thread.
    
    The original message must have been received by the authenticated user.
    This creates a new message record as a response in the same thread.
    
    **Request Body:**
    ```json
    {
        "response_text": "Thank you for your interest. The puppies will be available..."
    }
    ```
    
    **Returns:** Newly created response message
    """
    # Get the original message
    query = select(Message).where(
        Message.id == message_id,
        received_by(user)  # User must be the receiver of original message
    )
    result = await session.execute(query)
    original_message = result.scalar_one_or_none()
    
    if original_message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found or you are not the receiver"
        )
    
    reject_card_spoofing(response_data.response_text)

    # Mark original message as read
    original_message.mark_as_read()
    
    # Create response message in same thread
    response_message = Message(
        sender_id=original_message.receiver_id,  # The user, or Breedly Support for agents
        receiver_id=original_message.sender_id,  # Original sender is now the receiver
        thread_id=original_message.thread_id,
        content=response_data.response_text,
        context_type=original_message.context_type,
        context_id=original_message.context_id,
        is_read=False,
    )
    
    session.add(response_message)
    await support_service.register_message(session, response_message)
    await session.commit()
    await session.refresh(response_message)
    
    logger.info(
        f"User {user.id} responded to message {message_id} "
        f"with new message {response_message.id} in thread {original_message.thread_id}"
    )
    
    # In-app notification + email (message_received), like every other send path
    await notify_new_message(
        session, original_message.sender_id, "New message",
        f"You have a new message from {display_name(response_message.sender)}", response_message.id,
    )

    return response_message



@router.post("/offspring/{offspring_id}", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def send_offspring_message(
    offspring_id: UUID,
    message_data: OffspringMessageCreate,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Message:
    """
    Send a message about a specific offspring (authenticated users only).
    
    This endpoint creates a threaded conversation between a pet seeker and breeder
    about a specific offspring.
    
    **Authentication Required:** Yes (logged-in users only)
    
    **Request Body:**
    ```json
    {
        "message": "I'm interested in this puppy. Is it still available?",
        "receiver_id": "uuid-of-receiver",  // Required
        "thread_id": "uuid-of-thread"  // Optional - if not provided, generates new thread
    }
    ```
    
    **Behavior:**
    - If thread_id provided: uses it (continuing existing conversation)
    - If thread_id not provided: generates new thread_id (starting new conversation)
    - Creates notification for receiver
    
    **Returns:** Created message with thread_id
    """
    # Verify offspring exists
    offspring_query = select(Offspring).where(Offspring.id == offspring_id)
    offspring_result = await session.execute(offspring_query)
    offspring = offspring_result.scalar_one_or_none()
    
    if offspring is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Offspring not found"
        )
    
    reject_card_spoofing(message_data.message)

    # The receiver is never taken from the client (it allowed messaging/emailing
    # arbitrary users "about" any offspring). It is either the other participant
    # of the thread being continued, or the offspring's owner.
    if message_data.thread_id:
        first = await get_thread_for_participant(session, message_data.thread_id, user)
        if first.context_type != "offspring" or first.context_id != offspring_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Thread not found or access denied",
            )
        thread_id = message_data.thread_id
        receiver_id = other_participant(first, user.id)
    else:
        receiver_id = offspring.user_id
        if receiver_id == user.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot send a message to yourself",
            )
        # Reuse the existing conversation about this offspring instead of
        # starting a second one (e.g. two quick sends, or a stale page).
        thread_id = (await session.execute(
            select(Message.thread_id).where(
                Message.context_type == "offspring",
                Message.context_id == offspring_id,
                ((Message.sender_id == user.id) & (Message.receiver_id == receiver_id))
                | ((Message.sender_id == receiver_id) & (Message.receiver_id == user.id)),
            ).order_by(Message.created_at.asc()).limit(1)
        )).scalar_one_or_none() or uuid.uuid4()

    message = Message(
        sender_id=user.id,
        receiver_id=receiver_id,
        thread_id=thread_id,
        content=message_data.message,
        context_type="offspring",
        context_id=offspring_id,
        is_read=False,
    )

    session.add(message)
    await session.commit()
    await session.refresh(message)

    await notify_new_message(
        session, receiver_id, "New message about offspring",
        f"{display_name(user)} sent you a message about {offspring.name or 'an offspring'}",
        message.id,
    )

    logger.info(
        f"Message created: {message.id} from user {user.id} "
        f"to user {receiver_id} about offspring {offspring_id} in thread {thread_id}"
    )

    return message


@router.get("/threads/{thread_id}", response_model=ThreadResponse)
async def get_thread_messages(
    thread_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> ThreadResponse:
    """
    Get all messages in a thread (authenticated users only).
    
    Returns all messages in a conversation thread. Only participants can access it.
    
    **Authentication Required:** Yes (logged-in users only)
    
    **Authorization:**
    - User must be either sender or receiver of messages in the thread
    - Returns 404 if thread not found or user is not a participant
    
    **Returns:** Thread details with all messages and context
    """
    # Get all messages in the thread
    messages_query = select(Message).where(
        Message.thread_id == thread_id
    ).order_by(Message.created_at.asc())
    messages_result = await session.execute(messages_query)
    messages = messages_result.scalars().all()
    
    if not messages:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found"
        )
    
    # Participants are fixed by the first message; later (possibly injected)
    # messages must not grant access.
    me = acting_id(user, messages[0])  # Breedly Support for agents in a support thread
    if me is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found or access denied"
        )
    
    # Mark messages as read if user is the receiver
    for msg in messages:
        if msg.receiver_id == me and not msg.is_read:
            msg.mark_as_read()
    await session.commit()
    
    # Get context (offspring) details if available
    first_message = messages[0]
    offspring_context = None
    offspring_id = None
    
    if first_message.context_type == "offspring" and first_message.context_id:
        offspring_id = first_message.context_id
        offspring_query = select(Offspring).where(Offspring.id == offspring_id)
        offspring_result = await session.execute(offspring_query)
        offspring = offspring_result.scalar_one_or_none()
        
        if offspring:
            offspring_context = {
                "id": str(offspring.id),
                "name": offspring.name,
                "gender": offspring.gender,
                "age": offspring.age,
                "status": offspring.status,
                "price": float(offspring.price) if offspring.price else None,
                "primary_image_url": offspring.primary_image.image_path if offspring.primary_image else None
            }
    
    # Determine the other participant (breeder/pet_seeker)
    # For backward compatibility with frontend
    other_participant_ids = set()
    for msg in messages:
        if msg.sender_id != me:
            other_participant_ids.add(msg.sender_id)
        if msg.receiver_id != me:
            other_participant_ids.add(msg.receiver_id)
    
    # Get breeder and pet_seeker IDs for backward compatibility
    breeder_id = None
    pet_seeker_id = None
    
    for participant_id in other_participant_ids:
        participant_query = select(User).where(User.id == participant_id)
        participant_result = await session.execute(participant_query)
        participant = participant_result.scalar_one_or_none()
        if participant:
            if participant.is_breeder:
                breeder_id = participant.id
            else:
                pet_seeker_id = participant.id
    
    # If current user is breeder/pet_seeker, set their ID
    if user.is_breeder and not breeder_id:
        breeder_id = user.id
    elif not user.is_breeder and not pet_seeker_id:
        pet_seeker_id = user.id
    
    # Build thread message responses
    thread_messages = []
    for msg in messages:
        sender_name = display_name(msg.sender)
        sender_is_breeder = msg.sender.is_breeder if msg.sender else False
        
        # Get profile image URL
        sender_profile_image_url = None
        if msg.sender and msg.sender.profile_image_path:
            sender_profile_image_url = f"/storage/{msg.sender.profile_image_path}"
        
        thread_messages.append(ThreadMessageResponse(
            id=msg.id,
            sender_id=msg.sender_id,
            sender_name=sender_name,
            sender_is_breeder=sender_is_breeder,
            sender_profile_image_url=sender_profile_image_url,
            message=msg.content,
            created_at=msg.created_at,
            is_read=msg.is_read,
            is_mine=msg.sender_id == me,
        ))
    
    support_request = None
    if first_message.context_type == SUPPORT_CONTEXT:
        support_request = await support_service.get_by_thread(session, thread_id)

    logger.info(f"Thread {thread_id} accessed by user {user.id}")
    
    return ThreadResponse(
        thread_id=thread_id,
        offspring_id=offspring_id or uuid.uuid4(),  # Fallback for non-offspring threads
        breeder_id=breeder_id or uuid.uuid4(),  # Fallback
        pet_seeker_id=pet_seeker_id or uuid.uuid4(),  # Fallback
        messages=thread_messages,
        offspring=offspring_context,
        support_request=support_request,
    )


@router.get("/threads/offspring/{offspring_id}/check", response_model=dict)
async def check_offspring_thread(
    offspring_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    """
    Check if there's an existing thread for an offspring between current user and breeder.
    
    This endpoint helps avoid creating duplicate threads when a user wants to contact
    a breeder about an offspring they've already messaged about.
    
    **Authentication Required:** Yes (logged-in users only)
    
    **Returns:** 
    - thread_id: UUID of existing thread if found, null otherwise
    - has_thread: boolean indicating if thread exists
    """
    # Verify offspring exists
    offspring_query = select(Offspring).where(Offspring.id == offspring_id)
    offspring_result = await session.execute(offspring_query)
    offspring = offspring_result.scalar_one_or_none()
    
    if offspring is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Offspring not found"
        )
    
    # Check if there's an existing thread between this user and breeder for this offspring
    existing_thread_query = select(Message).where(
        Message.context_type == "offspring",
        Message.context_id == offspring_id,
        ((Message.sender_id == user.id) & (Message.receiver_id == offspring.user_id)) |
        ((Message.sender_id == offspring.user_id) & (Message.receiver_id == user.id))
    ).limit(1)
    existing_thread_result = await session.execute(existing_thread_query)
    existing_message = existing_thread_result.scalar_one_or_none()
    
    if existing_message:
        return {
            "has_thread": True,
            "thread_id": str(existing_message.thread_id)
        }
    else:
        return {
            "has_thread": False,
            "thread_id": None
        }



@router.get("/threads/offspring/{offspring_id}/count", response_model=dict)
async def count_offspring_threads(
    offspring_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> dict:
    """
    Count the number of unique conversation threads for a specific offspring.
    
    This endpoint counts distinct threads (unique conversations with different users)
    rather than individual messages. Useful for showing how many people have inquired
    about a specific offspring.
    
    **Authentication Required:** Yes (breeder only)
    
    **Returns:** 
    - offspring_id: UUID of the offspring
    - thread_count: Number of unique conversation threads
    """
    # Verify offspring exists and belongs to user
    offspring_query = select(Offspring).where(
        Offspring.id == offspring_id,
        Offspring.user_id == user.id
    )
    offspring_result = await session.execute(offspring_query)
    offspring = offspring_result.scalar_one_or_none()
    
    if offspring is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Offspring not found or does not belong to you"
        )
    
    # Count distinct thread_ids for this offspring
    thread_count_query = select(func.count(func.distinct(Message.thread_id))).where(
        Message.context_type == "offspring",
        Message.context_id == offspring_id
    )
    thread_count_result = await session.execute(thread_count_query)
    thread_count = thread_count_result.scalar()
    
    return {
        "offspring_id": str(offspring_id),
        "thread_count": thread_count or 0
    }
@router.post("/threads/{thread_id}/share-location", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def share_location_in_thread(
    thread_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Message:
    """
    Share breeder's location as a special location card message in a thread.

    Only breeders can share their location. Resolves the most relevant location:
    1. If thread is about an offspring, use the offspring's parent pet location
    2. Fall back to breeder's first published user location
    """
    if not user.is_breeder:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only breeders can share their location"
        )

    # Verify user is a participant in this thread
    thread_msg = await get_thread_for_participant(session, thread_id, user)

    # Get the other participant as receiver
    if thread_msg.sender_id == user.id:
        receiver_id = thread_msg.receiver_id
    else:
        receiver_id = thread_msg.sender_id

    # Resolve the most relevant location
    from app.models.location import Location
    from app.models.pet import Pet
    import json

    location = None

    # 1. If thread is about an offspring, try to get location from parent pets
    if thread_msg.context_type == "offspring" and thread_msg.context_id:
        offspring_query = select(Offspring).where(Offspring.id == thread_msg.context_id)
        offspring_result = await session.execute(offspring_query)
        offspring = offspring_result.scalar_one_or_none()

        if offspring:
            # Try mother's location first, then father's
            for parent_id in [offspring.mother_id, offspring.father_id]:
                if parent_id and not location:
                    pet_query = select(Pet).where(Pet.id == parent_id)
                    pet_result = await session.execute(pet_query)
                    pet = pet_result.scalar_one_or_none()
                    if pet and pet.location_id:
                        loc_query = select(Location).where(
                            Location.id == pet.location_id,
                            Location.is_published == True
                        )
                        loc_result = await session.execute(loc_query)
                        location = loc_result.scalar_one_or_none()

    # 2. Fall back to breeder's primary published user location
    if location is None:
        location_query = select(Location).where(
            Location.user_id == user.id,
            Location.is_published == True,
            Location.location_type == "user"
        ).limit(1)
        location_result = await session.execute(location_query)
        location = location_result.scalar_one_or_none()

    if location is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No published location found. Please add a location in your settings first."
        )

    location_data = {
        "__type": "location",
        "name": location.name or user.breedery_name or user.name or "Breeder Location",
        "address1": location.address1,
        "address2": location.address2,
        "city": location.city,
        "state": location.state,
        "zipcode": location.zipcode,
        "country": location.country,
        "latitude": location.latitude,
        "longitude": location.longitude,
    }

    message = Message(
        sender_id=user.id,
        receiver_id=receiver_id,
        thread_id=thread_id,
        content=json.dumps(location_data),
        context_type=thread_msg.context_type,
        context_id=thread_msg.context_id,
        is_read=False,
    )

    session.add(message)
    await support_service.register_message(session, message)
    await session.commit()
    await session.refresh(message)

    await notify_new_message(
        session, receiver_id, "Location shared",
        f"{display_name(user)} shared their location with you", message.id,
    )

    logger.info(f"Breeder {user.id} shared location in thread {thread_id}")

    return message


@router.get("/threads/{thread_id}/documents")
async def list_thread_documents(
    thread_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> list[dict]:
    """Documents the breeder shared in this chat, with 15-minute download links.

    Only the two participants may ask. A document drops out when the breeder
    deletes it or the share message is deleted.
    """
    from app.services.document_access import shared_documents_in_thread, sign_document_url

    await get_thread_for_participant(session, thread_id, user)
    docs = await shared_documents_in_thread(session, thread_id)
    return [
        {
            "id": d.id,
            "file_name": d.file_name,
            "file_type": d.file_type,
            "file_size": d.file_size,
            "url": sign_document_url(d.id),
        }
        for d in docs
    ]


@router.post("/threads/{thread_id}/share-documents", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def share_documents_in_thread(
    thread_id: UUID,
    user: User = Depends(current_active_user),
    session: AsyncSession = Depends(get_async_session),
) -> Message:
    """
    Share offspring documents as a special message in a thread.

    Only breeders can share documents. Finds documents attached to the
    offspring that the thread is about.
    """
    import json
    from app.models.document import Document

    if not user.is_breeder:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only breeders can share documents")

    # Verify thread participation
    thread_msg = await get_thread_for_participant(session, thread_id, user)

    # Must be about an offspring
    if thread_msg.context_type != "offspring" or not thread_msg.context_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This thread is not about an offspring")

    # Verify offspring belongs to breeder
    offspring_q = select(Offspring).where(Offspring.id == thread_msg.context_id, Offspring.user_id == user.id)
    offspring = (await session.execute(offspring_q)).scalar_one_or_none()
    if not offspring:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Offspring not found")

    # Get documents for this offspring
    docs_q = select(Document).where(
        Document.entity_type == "offspring", Document.entity_id == thread_msg.context_id
    ).order_by(Document.created_at)
    docs = (await session.execute(docs_q)).scalars().all()

    if not docs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No documents found for this offspring. Upload documents first.")

    receiver_id = thread_msg.receiver_id if thread_msg.sender_id == user.id else thread_msg.sender_id

    documents_data = {
        "__type": "documents",
        "offspring_name": offspring.name or "Offspring",
        "documents": [
            {
                "id": d.id,
                "file_name": d.file_name,
                "file_type": d.file_type,
                "file_size": d.file_size,
            }
            for d in docs
        ],
    }

    message = Message(
        sender_id=user.id,
        receiver_id=receiver_id,
        thread_id=thread_id,
        content=json.dumps(documents_data),
        context_type=thread_msg.context_type,
        context_id=thread_msg.context_id,
        is_read=False,
    )
    session.add(message)
    await session.commit()
    await session.refresh(message)

    await notify_new_message(
        session, receiver_id, "Documents shared",
        f"{display_name(user)} shared documents for {offspring.name or 'an offspring'} with you",
        message.id,
    )

    logger.info(f"Breeder {user.id} shared documents in thread {thread_id}")
    return message
