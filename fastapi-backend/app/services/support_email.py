"""Emails of the Contact support form. All user-supplied text is HTML-escaped."""
from html import escape

from app.config import Settings
from app.models.support_request import SupportRequest
from app.models.user import User
from app.schemas.support import CATEGORY_LABELS
from app.services.email_service import EmailService, base_wrapper

settings = Settings()

NO_SUBJECT = "(no subject)"


def _one_line(value: str) -> str:
    """User text for headers and "Label: value" lines, where a line break could fake another field."""
    return " ".join(value.split())


def _details_table(rows: list[tuple[str, str]]) -> str:
    cells = "".join(
        f'<tr><td style="padding: 8px 12px; font-weight: 600; color: #6b7280; width: 140px;">{escape(label)}</td>'
        f'<td style="padding: 8px 12px;">{escape(value)}</td></tr>'
        for label, value in rows
    )
    return f'<table style="width: 100%; border-collapse: collapse; font-size: 14px;">{cells}</table>'


async def send_support_emails(request: SupportRequest, user: User, message: str) -> None:
    """Email the request to SUPPORT_EMAIL and a confirmation to the user.

    Runs after the response, so a slow or failing SMTP server never affects the
    (already saved) request; EmailService logs failures.
    """
    email_service = EmailService(settings)
    category = CATEGORY_LABELS.get(request.category or "", "")
    subject = _one_line(request.subject or "") or NO_SUBJECT

    rows = [
        ("Request #", request.request_number),
        ("Category", category or "N/A"),
        ("Subject", subject),
        ("Name", _one_line(user.name or user.breedery_name or "") or "N/A"),
        ("Email", user.email),
        ("User ID", str(user.id)),
        ("Account type", user.account_type),
        ("Sent at", request.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")),
    ]
    await email_service.send_email(
        to=settings.support_email,
        subject=f"[{request.request_number}] {category + ': ' if category else ''}{subject}",
        html=base_wrapper(f"""
          <h3 style="font-size: 18px; font-weight: 600;">Support request {request.request_number}</h3>
          {_details_table(rows)}
          <p style="padding: 16px; background: #f9fafb; border-radius: 8px; white-space: pre-wrap;
                    font-size: 14px; line-height: 1.6; color: #4b5563;">{escape(message)}</p>
          <p style="font-size: 12px; color: #9ca3af;">Reply from Breedly Messages, not to this email.</p>
        """),
        text="\n".join(f"{label}: {value}" for label, value in rows) + f"\n\n{message}",
        kind="support",
    )

    name = _one_line(user.name or "") or "there"
    note = "Our team will reply in your Breedly Messages, in the conversation with Breedly Support."
    await email_service.send_email(
        to=user.email,
        subject=f"Breedly Support — Request {request.request_number} received",
        html=base_wrapper(f"""
          <h3 style="font-size: 18px; font-weight: 600;">Hi {escape(name)}, we got your request!</h3>
          {_details_table([("Request #", request.request_number), ("Subject", subject)])}
          <p style="font-size: 14px; line-height: 1.6; color: #4b5563;">{note}</p>
        """),
        text=f"Your support request {request.request_number} has been received. Subject: {subject}\n\n{note}",
        kind="support",
    )
