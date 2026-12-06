"""Pure, DB-free rules for the instant mobile switch (unit-tested on their own)."""
import hashlib
from typing import Optional

from app.models.user import User

# Frontend route that redeems a code; the QR is <frontend>/m#<code>
SIGNIN_PATH = "/m"
DEFAULT_TARGET = "/dashboard"
TARGET_MAX_LENGTH = 500  # matches mobile_signin_tokens.target_path
# Pages that make no sense to land on after signing in
_BLOCKED_PREFIXES = (SIGNIN_PATH, "/login", "/logout", "/register", "/auth", "/reset-password", "/verify-email")


def code_hash(code: Optional[str]) -> str:
    """Only this fingerprint is stored; the raw code exists in the QR alone."""
    return hashlib.sha256((code or "").encode("utf-8")).hexdigest()


def signin_url(frontend_url: str, code: str) -> str:
    """The code goes in the #fragment so browsers never send it to a server (logs, Referer)."""
    return f"{frontend_url.rstrip('/')}{SIGNIN_PATH}#{code}"


def safe_target(path: Optional[str]) -> str:
    """Only same-site app paths; anything odd falls back to the dashboard."""
    path = (path or "").strip()
    if (not path.startswith("/") or path.startswith("//") or "\\" in path or "://" in path
            or len(path) > TARGET_MAX_LENGTH or any(c in path for c in "\r\n\t")):
        return DEFAULT_TARGET
    bare = path.split("?", 1)[0].split("#", 1)[0]
    if any(bare == p or bare.startswith(p + "/") for p in _BLOCKED_PREFIXES):
        return DEFAULT_TARGET
    return path


def display_name(user: User) -> str:
    """Breedery name for breeders, else the person's name."""
    if user.is_breeder and user.breedery_name:
        return user.breedery_name
    return user.name or user.breedery_name or "your Breedly account"


def mask_email(email: Optional[str]) -> str:
    """l•••@example.com: enough to recognise your account, not enough to harvest addresses."""
    if not email or "@" not in email:
        return ""
    local, domain = email.split("@", 1)
    return f"{local[:1]}•••@{domain}"
