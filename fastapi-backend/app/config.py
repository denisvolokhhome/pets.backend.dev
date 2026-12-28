"""Application configuration using Pydantic Settings."""

import os
from typing import List, Optional
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Database Configuration
    database_url: str = Field(
        ...,
        description="PostgreSQL database URL with asyncpg driver"
    )
    db_pool_size: int = Field(
        default=5, ge=1, le=50,
        description="SQLAlchemy pool size per worker process (DB_POOL_SIZE)"
    )
    db_max_overflow: int = Field(
        default=10, ge=0, le=50,
        description="Extra connections per worker beyond the pool (DB_MAX_OVERFLOW)"
    )
    db_pool_timeout: int = Field(
        default=30, ge=1, le=120,
        description="Seconds to wait for a free connection before failing (DB_POOL_TIMEOUT)"
    )

    # Authentication Configuration
    secret_key: str = Field(
        ...,
        min_length=32,
        description="Secret key for JWT token generation"
    )
    jwt_lifetime_seconds: int = Field(
        default=3600,
        ge=300,
        le=86400,
        description="JWT token lifetime in seconds (5 min to 24 hours)"
    )

    # Storage Configuration
    storage_path: str = Field(
        default="storage/app",
        description="Path to storage directory for uploaded files"
    )
    export_path: str = Field(
        default="private/exports",
        description="Private directory for data export ZIPs (must NOT be under the public storage dir)"
    )
    storage_url: str = Field(
        default="/storage",
        description="URL prefix for serving static files"
    )

    # Object storage (RustFS / S3). Uploads live here; STORAGE_PATH only holds
    # pre-migration local copies.
    object_storage: str = Field(
        default="s3",
        description="'s3' (RustFS or any S3-compatible store) or 'memory' (tests only)"
    )
    s3_endpoint_url: str = Field(default="http://localhost:9000", description="S3 API endpoint")
    s3_access_key: str = Field(default="", description="S3 access key")
    s3_secret_key: str = Field(default="", description="S3 secret key")
    s3_region: str = Field(default="us-east-1", description="S3 region name")
    s3_photos_bucket: str = Field(default="photos", description="Bucket for uploaded images")
    s3_documents_bucket: str = Field(default="documents", description="Private bucket for documents")

    # Application Configuration
    app_name: str = Field(
        default="Pet Breeding API",
        description="Application name"
    )
    debug: bool = Field(
        default=False,
        description="Enable debug mode"
    )
    environment: str = Field(
        default="development",
        description="Deployment environment: development, staging or production. "
                    "Production enables strict email validation (no reserved domains such as .test)."
    )

    enable_api_docs: Optional[bool] = Field(
        default=None,
        description="Serve /api/docs, /api/redoc and /api/openapi.json. "
                    "Unset = everywhere except production. Read it through api_docs_enabled."
    )

    @field_validator("enable_api_docs", mode="before")
    @classmethod
    def parse_enable_api_docs(cls, v):
        """An empty value in .env means unset."""
        return None if v == "" else v

    # Client IP resolution (rate limiting). The app sits behind Cloudflare Tunnel + nginx,
    # so the socket peer is a proxy and X-Forwarded-For's leftmost entry is client-controlled.
    client_ip_header: str = Field(
        default="",
        description="Header set by the edge that carries the real client IP and cannot be "
                    "forged by clients, e.g. CF-Connecting-IP behind Cloudflare. Empty = unused."
    )
    trusted_proxy_hops: int = Field(
        default=1,
        description="Number of reverse proxies in front of the app that append to "
                    "X-Forwarded-For. The client IP is taken that many entries from the right; "
                    "0 ignores X-Forwarded-For entirely."
    )
    allowed_origins: str = Field(
        default="http://localhost:3000",
        description="Comma-separated list of allowed CORS origins"
    )

    # Server Configuration
    host: str = Field(
        default="0.0.0.0",
        description="Server host"
    )
    port: int = Field(
        default=8000,
        ge=1,
        le=65535,
        description="Server port"
    )

    # Redis Configuration
    redis_url: str = Field(
        default="redis://localhost:6379/0",
        description="Redis connection URL for caching"
    )

    # Geocoding Configuration
    # US ZIP codes resolve offline from app/data/us_zip_codes.csv.gz; Nominatim
    # is only a fallback (reverse lookups outside the US, non-US addresses).
    nominatim_url: str = Field(
        default="https://nominatim.openstreetmap.org",
        description="Nominatim geocoding service URL"
    )
    nominatim_user_agent: str = Field(
        default="Breedly/1.0 (+https://breedly.us)",
        description="User-Agent sent to Nominatim. Its usage policy requires one that "
                    "identifies the application and a way to contact it."
    )
    nominatim_timeout_seconds: float = Field(
        default=3.0,
        ge=0.5,
        le=10.0,
        description="Timeout for one Nominatim request"
    )
    nominatim_cooldown_seconds: int = Field(
        default=300,
        ge=0,
        le=3600,
        description="After Nominatim refuses or fails a request, skip it for this long"
    )
    geocoding_rate_limit: float = Field(
        default=1.0,
        ge=0.1,
        le=1.0,
        description="Nominatim requests per second, process-wide (its policy allows at most 1)"
    )
    geocoding_cache_ttl: int = Field(
        default=86400,
        ge=3600,
        le=604800,
        description="Geocoding cache TTL in seconds (1 hour to 7 days)"
    )

    # Image Upload Configuration
    max_image_size_mb: int = Field(
        default=10,
        ge=1,
        le=50,
        description="Maximum image size in megabytes"
    )
    allowed_image_types: str = Field(
        default="image/jpeg,image/png,image/webp",
        description="Comma-separated list of allowed image MIME types"
    )
    image_max_width: int = Field(
        default=1920,
        ge=100,
        le=4096,
        description="Maximum image width in pixels"
    )
    image_max_height: int = Field(
        default=1920,
        ge=100,
        le=4096,
        description="Maximum image height in pixels"
    )
    image_quality: int = Field(
        default=85,
        ge=1,
        le=100,
        description="Image compression quality (1-100)"
    )

    # Google OAuth Configuration
    google_oauth_client_id: str = Field(
        default="",
        description="Google OAuth 2.0 client ID"
    )
    google_oauth_client_secret: str = Field(
        default="",
        description="Google OAuth 2.0 client secret"
    )
    google_oauth_redirect_uri: str = Field(
        default="http://breedly.com:8000/api/auth/google/callback",
        description="Google OAuth redirect URI"
    )
    frontend_url: str = Field(
        default="http://breedly.com:4200",
        description="Frontend URL for OAuth redirects"
    )

    # Breeding planner reminders
    planner_reminders_enabled: bool = Field(
        default=True,
        description="Run the hourly breeding milestone reminder sweep"
    )
    planner_reminder_interval_seconds: int = Field(
        default=3600,
        ge=60,
        description="Seconds between breeding milestone reminder sweeps"
    )

    # Admin Dashboard Configuration
    admin_api_key: str = Field(
        default="",
        description="Secret API key for admin dashboard access"
    )

    # Prometheus metrics (docs/metrics.md)
    metrics_token: str = Field(
        default="",
        description="Bearer token for GET /metrics; empty = the endpoint answers 404"
    )

    # Stripe / Billing Configuration
    stripe_api_key: str = Field(
        default="",
        description="Stripe API secret key for payment processing"
    )
    stripe_webhook_secret: str = Field(
        default="",
        description="Stripe webhook signing secret for signature verification"
    )
    billing_encryption_key: str = Field(
        default="",
        description="Encryption key for AES-256 field-level encryption of billing data"
    )

    # SMTP / Email Configuration
    smtp_host: str = Field(
        default="",
        description="SMTP server hostname"
    )
    smtp_port: int = Field(
        default=587,
        description="SMTP server port"
    )

    @field_validator("smtp_port", mode="before")
    @classmethod
    def parse_smtp_port(cls, v):
        """Handle empty string for smtp_port."""
        if v == "" or v is None:
            return 587
        return int(v)
    smtp_user: str = Field(
        default="",
        description="SMTP username"
    )
    smtp_password: str = Field(
        default="",
        description="SMTP password"
    )
    smtp_from_email: str = Field(
        default="noreply@breedly.us",
        description="Default sender email address"
    )
    smtp_from_name: str = Field(
        default="Breedly",
        description="Default sender display name"
    )
    smtp_tls: bool = Field(
        default=True,
        description="Use TLS for SMTP connection"
    )

    # Contact support (docs/api-contract-support.md)
    support_email: str = Field(
        default="support@breedly.us",
        description="Address that receives Contact support requests"
    )
    support_agent_emails: str = Field(
        default="",
        description="Comma-separated emails of accounts that answer support requests as "
                    "'Breedly Support'. Only verified accounts count; superusers are always agents."
    )

    # Feature Flags
    enable_service_providers: bool = Field(
        default=False,
        description="Enable the service provider account type (registration, service listings, "
                     "public search/profile). Disabled pre-launch; existing service-provider "
                     "accounts are locked out of provider-only endpoints while this is off."
    )

    enable_waitlist: bool = Field(
        default=False,
        description="Enable breeder waitlists & manually tracked deposits. Off by default; "
                    "must match the frontend's environment.enableWaitlist."
    )

    enable_billing: bool = Field(
        default=False,
        description="Enable paid plans: pricing, checkout, the Subscription page and plan usage "
                    "limits. Off pre-launch: every breeder sits on the free plan with no limits. "
                    "Must match the frontend's environment.enableBilling."
    )

    enable_turnstile: bool = Field(
        default=False,
        description="Require a Cloudflare Turnstile token (X-Turnstile-Token header) on "
                    "register, login and password-reset requests. Must match the frontend's "
                    "environment.enableTurnstile."
    )
    turnstile_secret_key: str = Field(
        default="",
        description="Cloudflare Turnstile secret key used for siteverify"
    )

    enable_search_alerts: bool = Field(
        default=False,
        description="Enable saved search alerts ('Notify me when pets are available') and their "
                    "email digest sweep. Must match the frontend's environment.enableSearchAlerts."
    )
    search_alert_interval_seconds: int = Field(
        default=900,
        ge=60,
        description="Seconds between search alert sweeps (each alert still emails at most once a day)"
    )
    public_api_url: str = Field(
        default="",
        description="Public origin of this API (e.g. https://api.breedly.us), used to build absolute "
                    "image and one-click unsubscribe URLs in emails. Empty: emails go without them."
    )

    @field_validator("smtp_tls", mode="before")
    @classmethod
    def parse_smtp_tls(cls, v):
        """Handle empty string for smtp_tls."""
        if v == "" or v is None:
            return True
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator("enable_service_providers", mode="before")
    @classmethod
    def parse_enable_service_providers(cls, v):
        """Handle empty string for enable_service_providers (falls back to default: False)."""
        if v == "" or v is None:
            return False
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator("enable_waitlist", mode="before")
    @classmethod
    def parse_enable_waitlist(cls, v):
        """Handle empty string for enable_waitlist (falls back to default: False)."""
        if v == "" or v is None:
            return False
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator("enable_turnstile", mode="before")
    @classmethod
    def parse_enable_turnstile(cls, v):
        """Handle empty string for enable_turnstile (falls back to default: False)."""
        if v == "" or v is None:
            return False
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator("enable_search_alerts", mode="before")
    @classmethod
    def parse_enable_search_alerts(cls, v):
        """Handle empty string for enable_search_alerts (falls back to default: False)."""
        if v == "" or v is None:
            return False
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    @field_validator("enable_billing", mode="before")
    @classmethod
    def parse_enable_billing(cls, v):
        """Handle empty string for enable_billing (falls back to default: False)."""
        if v == "" or v is None:
            return False
        if isinstance(v, str):
            return v.lower() in ("true", "1", "yes")
        return bool(v)

    model_config = SettingsConfigDict(
        env_file=".env" if not os.getenv("TESTING") else None,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, v: str) -> str:
        """Validate that database URL uses asyncpg driver."""
        if not v.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "DATABASE_URL must use asyncpg driver (postgresql+asyncpg://)"
            )
        return v

    @field_validator("secret_key")
    @classmethod
    def validate_secret_key(cls, v: str) -> str:
        """Validate that secret key is sufficiently long."""
        if len(v) < 32:
            raise ValueError(
                "SECRET_KEY must be at least 32 characters long for security"
            )
        return v

    @property
    def is_production(self) -> bool:
        return self.environment.strip().lower() == "production"

    @property
    def api_docs_enabled(self) -> bool:
        """Whether the API docs are public: ENABLE_API_DOCS, or by environment when it is unset."""
        if self.enable_api_docs is None:
            return not self.is_production
        return self.enable_api_docs

    def get_allowed_origins_list(self) -> List[str]:
        """Parse allowed origins from comma-separated string."""
        return [origin.strip() for origin in self.allowed_origins.split(",")]

    def get_support_agent_emails(self) -> List[str]:
        """Parse support agent emails from comma-separated string."""
        return [e.strip() for e in self.support_agent_emails.split(",") if e.strip()]

    def get_allowed_image_types_list(self) -> List[str]:
        """Parse allowed image types from comma-separated string."""
        return [mime_type.strip() for mime_type in self.allowed_image_types.split(",")]

    @property
    def max_image_size_bytes(self) -> int:
        """Get maximum image size in bytes."""
        return self.max_image_size_mb * 1024 * 1024
