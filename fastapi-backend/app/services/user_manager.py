"""User manager for fastapi-users authentication system."""
import uuid
import logging
from typing import Optional

from fastapi import Request, Response
from fastapi_users import BaseUserManager, UUIDIDMixin

from app.models.user import User
from app.config import Settings
from app.metrics import SIGNUPS
from app.services.email_service import EmailService

logger = logging.getLogger(__name__)


class UserManager(UUIDIDMixin, BaseUserManager[User, uuid.UUID]):
    """
    Custom user manager for handling user lifecycle events.

    Extends fastapi-users BaseUserManager with email-powered hooks for:
    - User registration (welcome email)
    - Password reset requests
    - Email verification requests
    """

    def __init__(self, user_db, settings: Settings):
        super().__init__(user_db)
        self.settings = settings
        self.reset_password_token_secret = settings.secret_key
        self.verification_token_secret = settings.secret_key
        self.reset_password_token_lifetime_seconds = 3600  # 1 hour
        self.verification_token_lifetime_seconds = settings.jwt_lifetime_seconds
        self.email_service = EmailService(settings)

    async def on_after_register(
        self, user: User, request: Optional[Request] = None
    ) -> None:
        logger.info("User %s registered with email %s", user.id, user.email)
        SIGNUPS.inc()
        await self.email_service.send_welcome(
            to=user.email, name=user.name or user.email
        )
        # Auto-request email verification for non-OAuth users
        if not user.is_verified:
            try:
                await self.request_verify(user, request)
            except Exception as e:
                logger.warning("Failed to send verification email for user %s: %s", user.id, e)

        # Assign default FREE subscription for breeder accounts
        if user.is_breeder:
            try:
                from app.services.billing_service import billing_service
                session = self.user_db.session
                await billing_service.create_default_subscription(session, user.id)
                logger.info("Default FREE subscription assigned to breeder %s", user.id)
            except Exception as e:
                logger.error("Failed to assign default subscription for breeder %s: %s", user.id, e)

        await self._link_waitlist_entries(user)

    async def on_after_login(
        self, user: User, request: Optional[Request] = None, response: Optional[Response] = None
    ) -> None:
        await self._link_waitlist_entries(user)

    async def on_after_verify(
        self, user: User, request: Optional[Request] = None
    ) -> None:
        await self._link_waitlist_entries(user)

    async def _link_waitlist_entries(self, user: User) -> None:
        """Attach manual waitlist entries to this account once its email is verified.

        Shared by register, password login, Google login and email verification; never
        breaks any of them.
        """
        if not self.settings.enable_waitlist or not user.is_verified:
            return
        try:
            from app.database import async_session_maker
            from app.services.waitlist_service import waitlist_service
            async with async_session_maker() as session:
                count = await waitlist_service.link_by_email(session, user)
            if count:
                logger.info("Linked %s waitlist entries to user %s", count, user.id)
        except Exception:
            logger.exception("Failed to link waitlist entries for user %s", user.id)

    async def on_after_forgot_password(
        self, user: User, token: str, request: Optional[Request] = None
    ) -> None:
        logger.info("Password reset requested for user %s", user.id)
        await self.email_service.send_password_reset(
            to=user.email,
            token=token,
            frontend_url=self.settings.frontend_url,
        )

    async def on_after_request_verify(
        self, user: User, token: str, request: Optional[Request] = None
    ) -> None:
        logger.info("Verification requested for user %s", user.id)
        await self.email_service.send_verification(
            to=user.email,
            token=token,
            name=user.name or user.email,
            frontend_url=self.settings.frontend_url,
        )

    async def authenticate(self, credentials) -> Optional[User]:
        """Override to return a specific error for suspended accounts."""
        user = await super().authenticate(credentials)
        if user is None:
            # Check if the user exists but is inactive (suspended)
            try:
                found = await self.user_db.get_by_email(credentials.username)
                if found and not found.is_active:
                    from fastapi import HTTPException
                    raise HTTPException(
                        status_code=403,
                        detail="Your account has been deactivated. Please contact support for further investigation.",
                    )
            except HTTPException:
                raise
            except Exception:
                pass
        return user

    async def validate_password(
        self, password: str, user: Optional[User] = None
    ) -> None:
        if len(password) < 8:
            raise ValueError("Password must be at least 8 characters long")
        if len(password) > 100:
            raise ValueError("Password must be at most 100 characters long")
        if not any(c.isalpha() for c in password):
            raise ValueError("Password must contain at least one letter")
        if not any(c.isdigit() for c in password):
            raise ValueError("Password must contain at least one digit")
        if user and password.lower() == user.email.lower():
            raise ValueError("Password cannot be the same as email")
