"""FastAPI application entry point."""

from contextlib import asynccontextmanager
from typing import AsyncGenerator
import asyncio
import logging
import mimetypes
import os
import time

from fastapi import FastAPI, Request, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pathlib import Path
from sqlalchemy.exc import NoResultFound
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings
from app.utils.email_policy import apply_email_validator_environment
from app.routers import auth, pets, breeds, breedings, locations, users, geocoding, search, messages, offsprings, favorites, notifications, notification_preferences, admin_stats, admin_users, support, genealogy, billing, reviews, pet_import
from app.routers.service_categories import router as service_categories_router
from app.routers.services import router as services_router
from app.routers import breeding_planner
from app.routers import waitlist
from app.routers import litter_applications, heat_cycles
from app.routers import offspring_weights
from app.routers import mobile_signin
from app.routers import search_alerts
from app.routers import documents, exports
from app.routers import metrics as metrics_router

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


class LoggingMiddleware:
    """Pure ASGI middleware to log all requests and responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive, send)
        request_id = id(request)
        start_time = time.time()

        logger.info(
            f"Request started: {request.method} {request.url.path}",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "client": request.client.host if request.client else None,
            },
        )

        status_code = 500

        async def send_with_logging(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_with_logging)
            duration = time.time() - start_time
            logger.info(
                f"Request completed: {request.method} {request.url.path} [{status_code}] {round(duration * 1000, 2)}ms",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status_code,
                    "duration_ms": round(duration * 1000, 2),
                },
            )
        except Exception as exc:
            duration = time.time() - start_time
            try:
                error_message = str(exc)
            except Exception:
                error_message = f"{type(exc).__name__} (error message unavailable)"
            logger.error(
                f"Request failed",
                exc_info=True,
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": round(duration * 1000, 2),
                    "error_type": type(exc).__name__,
                    "error_message": error_message,
                },
            )
            raise


# Create settings instance for the application
settings = Settings()
apply_email_validator_environment()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan manager for startup and shutdown events."""
    # Startup: Create storage directory if it doesn't exist
    storage_path = Path(settings.storage_path)
    storage_path.mkdir(parents=True, exist_ok=True)
    Path(settings.export_path).mkdir(parents=True, exist_ok=True)
    from app.services.data_export_service import assert_export_dir_private
    # Defence in depth: keep exports out of the whole storage tree (only STORAGE_PATH itself is served)
    assert_export_dir_private(Path(settings.export_path), Path(settings.storage_path).parent)

    # Initialize IP hash key for rate limiter
    from app.middleware.rate_limiter import set_ip_hash_key
    set_ip_hash_key(settings.secret_key)
    
    print(f"✓ Storage directory created/verified at: {storage_path.absolute()}")
    print(f"✓ Application started: {settings.app_name}")
    print(f"✓ Debug mode: {settings.debug}")

    # Breeding milestone reminders (never under tests)
    from app.services.breeding_reminder_service import start_reminder_loop, stop_reminder_loop
    reminder_task = None
    photo_copy_task = None
    if os.environ.get("TESTING") != "1":
        from app.database import async_session_maker
        from app.services.data_export_service import sweep_exports
        from app.services.object_storage import get_object_storage
        try:
            await asyncio.to_thread(get_object_storage().ensure_buckets)
            print("✓ Object storage buckets verified")
            from app.services.storage_migration import start_storage_migration
            photo_copy_task = await start_storage_migration(async_session_maker, get_object_storage(), storage_path)
            print("✓ Documents moved to object storage; copying photos in the background")
        except Exception as exc:  # noqa: BLE001 — /health reports storage; the move retries next start
            print(f"✗ Object storage setup failed: {exc}")
        try:
            await sweep_exports(async_session_maker, startup=True)
        except Exception as exc:  # noqa: BLE001 — never block startup on cleanup
            print(f"⚠ Data export sweep failed: {exc}")
    if settings.planner_reminders_enabled and os.environ.get("TESTING") != "1":
        reminder_task = start_reminder_loop(settings.planner_reminder_interval_seconds)
    # Saved search alert digests (never under tests)
    from app.services.search_alert_service import start_search_alert_loop, stop_search_alert_loop
    search_alert_task = None
    if settings.enable_search_alerts and os.environ.get("TESTING") != "1":
        search_alert_task = start_search_alert_loop(settings.search_alert_interval_seconds)

    from app.metrics import forget_dead_workers
    forget_dead_workers()

    yield

    # Shutdown
    if reminder_task is not None:
        await stop_reminder_loop(reminder_task)
    if search_alert_task is not None:
        await stop_search_alert_loop(search_alert_task)
    if photo_copy_task is not None and not photo_copy_task.done():
        photo_copy_task.cancel()  # resumes on the next start (copies are idempotent)
    print(f"✓ Application shutdown: {settings.app_name}")


# Create FastAPI application
app = FastAPI(
    title=settings.app_name,
    description="""
    Pet Breeding Management System API
    
    This API provides comprehensive management for pet breeding operations including:
    
    * **Authentication**: User registration, login, and JWT-based authentication
    * **User Profiles**: Manage breedery information, profile images, and search tags
    * **Pets**: Complete CRUD operations for pet records with image upload support
    * **Breeds**: Management of dog breed information
    * **Litters**: Tracking of puppy breedings
    * **Locations**: Management of breeder locations
    
    ## Authentication
    
    Most endpoints require authentication using JWT tokens. To authenticate:
    
    1. Register a new user at `/api/auth/register`
    2. Login at `/api/auth/jwt/login` to receive a JWT token
    3. Include the token in the `Authorization` header as `Bearer <token>`
    
    ## API Contract
    
    This API maintains compatibility with the Laravel implementation, ensuring:
    - Same URL structure with `/api/` prefix
    - Consistent JSON request/response formats
    - UUID primary keys for main entities
    - Soft deletion for pets (is_deleted flag)
    
    ## Features
    
    - **UUID Primary Keys**: All main entities use UUID v4 for primary keys
    - **Async Operations**: All database operations use async/await patterns
    - **Image Processing**: Automatic image optimization and resizing
    - **Soft Deletion**: Pets are soft-deleted (is_deleted flag) for data preservation
    - **Health Records**: Comprehensive tracking of pet health information
    - **Referential Integrity**: Foreign key constraints ensure data consistency
    - **User Isolation**: Users can only access their own locations and pets
    
    ## Error Handling
    
    All errors return consistent JSON responses with:
    - `detail`: Human-readable error message
    - `error_code`: Machine-readable error code
    
    Common HTTP status codes:
    - `200`: Success
    - `201`: Created
    - `204`: No Content (successful deletion)
    - `401`: Unauthorized (authentication required)
    - `403`: Forbidden (not authorized)
    - `404`: Not Found
    - `422`: Validation Error
    - `500`: Internal Server Error
    
    ## Additional Documentation
    
    For detailed API usage examples, see the [API Documentation](API_DOCUMENTATION.md) file.
    
    ## Rate Limiting
    
    Currently no rate limiting is enforced, but may be added in future versions.
    """,
    version="0.1.0",
    # Without the schema URL FastAPI serves none of the docs pages either
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json" if settings.api_docs_enabled else None,
    lifespan=lifespan,
    contact={
        "name": "API Support",
        "email": "support@example.com",
    },
    license_info={
        "name": "Proprietary",
        "url": "https://example.com/license",
    },
    openapi_tags=[
        {
            "name": "auth",
            "description": "Authentication operations including registration, login, and password management.",
        },
        {
            "name": "users",
            "description": "User profile management. Update profile information, manage breedery details, and upload profile images.",
        },
        {
            "name": "pets",
            "description": "Pet management operations. Create, read, update, and delete pet records. Upload pet images and manage health records.",
        },
        {
            "name": "breeds",
            "description": "Dog breed management. Manage breed information and classifications.",
        },
        {
            "name": "breedings",
            "description": "Breeding management. Track puppy breedings and associate pets with breedings.",
        },
        {
            "name": "locations",
            "description": "Location management. Manage breeder locations and facilities.",
        },
        {
            "name": "geocoding",
            "description": "Geocoding operations. Convert between ZIP codes and coordinates.",
        },
        {
            "name": "search",
            "description": "Location-based search operations. Find breeders and pets near a geographic location.",
        },
        {
            "name": "messages",
            "description": "Breeder-user communication. Anonymous users can contact breeders, and breeders can manage their messages.",
        },
        {
            "name": "offsprings",
            "description": "Offspring management. Breeders can manage individual animals from litters, and pet seekers can browse available offsprings.",
        },
        {
            "name": "favorites",
            "description": "Favorites management. Pet seekers can save offsprings to their favorites list for easy access.",
        },
        {
            "name": "notifications",
            "description": "Notification management. Breeders receive notifications for favorites and messages about their offsprings.",
        },
    ],
)

# Add billing security headers middleware
from app.middleware.billing_security_headers import BillingSecurityHeadersMiddleware
app.add_middleware(BillingSecurityHeadersMiddleware)

# Add billing rate limiter middleware
from app.middleware.billing_rate_limiter import BillingRateLimiterMiddleware
app.add_middleware(BillingRateLimiterMiddleware)

# Add logging middleware
app.add_middleware(LoggingMiddleware)

# Request metrics, exposed at /metrics (app/routers/metrics.py)
from app.middleware.metrics import MetricsMiddleware
app.add_middleware(MetricsMiddleware)

# CORS is added last so it is the OUTERMOST middleware (Starlette wraps in
# reverse order of registration). That way responses produced by inner
# middleware — e.g. the billing rate limiter's 429 — still carry CORS headers;
# otherwise browsers surface them as opaque "status 0" network errors.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_allowed_origins_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Mount static files for image serving
# Ensure storage directory exists before mounting
#
# Photos live in the object storage "photos" bucket under their stored path
# ("<upload dir name>/<file>", e.g. "storage/x.jpg" when STORAGE_PATH=/app/storage),
# and URLs stay "/storage/<stored path>". Only that prefix is served; documents
# ("doc_*") never are — they go through signed links (app/routers/documents.py).
# While pre-migration local copies exist, a photo missing from the bucket is
# served from STORAGE_PATH.
upload_dir = Path(settings.storage_path)
PHOTO_CACHE_CONTROL = "public, max-age=31536000, immutable"


@app.api_route(f"{settings.storage_url.rstrip('/')}/{upload_dir.resolve().name}/{{rest:path}}", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_photo(rest: str) -> Response:
    from app.services.object_storage import ObjectNotFoundError, get_object_storage, photos_bucket

    parts = rest.split("/")
    if not rest or "\\" in rest or any(p in ("", ".", "..") for p in parts) or parts[-1].startswith("doc_"):
        raise HTTPException(status_code=404, detail="Not found")
    key = f"{upload_dir.resolve().name}/{rest}"
    try:
        obj = await asyncio.to_thread(get_object_storage().get, photos_bucket(), key)
        data, content_type = obj.data, obj.content_type
    except ObjectNotFoundError:
        root = upload_dir.resolve()
        local = (root / rest).resolve()
        if root not in local.parents or not local.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        data = await asyncio.to_thread(local.read_bytes)
        content_type = mimetypes.guess_type(local.name)[0] or "application/octet-stream"
    return Response(content=data, media_type=content_type, headers={"Cache-Control": PHOTO_CACHE_CONTROL})


@app.get("/")
async def root() -> dict:
    """Root endpoint returning API information."""
    info = {
        "name": settings.app_name,
        "version": "0.1.0",
        "status": "operational",
    }
    if app.openapi_url:
        info["docs"] = app.docs_url
    return info


# Include routers
app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(mobile_signin.router)
app.include_router(users.router, tags=["users"])
app.include_router(pets.router, tags=["pets"])
app.include_router(breeds.router, tags=["breeds"])
# Planner first: its /api/breedings/milestones/... paths must not reach /{breeding_id} routes
app.include_router(breeding_planner.router)
app.include_router(waitlist.router)
# Before breedings: /api/breedings/public/{id} and /api/breedings/{id}/applications
app.include_router(litter_applications.router)
app.include_router(heat_cycles.router)
app.include_router(offspring_weights.router)
app.include_router(breedings.router, tags=["breedings"])
app.include_router(locations.router, tags=["locations"])
app.include_router(geocoding.router, tags=["geocoding"])
app.include_router(search.router, tags=["search"])
app.include_router(search_alerts.router)
app.include_router(messages.router, tags=["messages"])
app.include_router(offsprings.router, tags=["offsprings"])
app.include_router(favorites.router, tags=["favorites"])
app.include_router(notifications.router, tags=["notifications"])
app.include_router(notification_preferences.router, tags=["notification-preferences"])
app.include_router(admin_stats.router, tags=["admin-stats"])
app.include_router(admin_users.router, tags=["admin-users"])
app.include_router(support.router, tags=["support"])
app.include_router(genealogy.router, tags=["genealogy"])
app.include_router(billing.router, tags=["billing"])
app.include_router(reviews.router, tags=["reviews"])
app.include_router(exports.router)
app.include_router(documents.router)
app.include_router(pet_import.router)
app.include_router(service_categories_router)
app.include_router(services_router)
app.include_router(metrics_router.router)


@app.get("/health")
async def health_check():
    """Health check endpoint. 503 when object storage is unreachable, so deploys roll back."""
    from app.services.object_storage import get_object_storage
    try:
        await asyncio.to_thread(get_object_storage().ping)
    except Exception as exc:  # noqa: BLE001
        logger.error("Health check: object storage unreachable: %s", exc)
        return JSONResponse(status_code=503, content={"status": "unhealthy", "storage": "unreachable"})
    return {
        "status": "healthy",
        "app_name": settings.app_name,
        "storage": "ok",
    }


# Global exception handlers

@app.exception_handler(NoResultFound)
async def not_found_handler(request: Request, exc: NoResultFound) -> JSONResponse:
    """Handle SQLAlchemy NoResultFound exceptions."""
    logger.warning(f"Resource not found: {request.url.path}")
    return JSONResponse(
        status_code=404,
        content={
            "detail": "Resource not found",
            "error_code": "NOT_FOUND"
        }
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Handle HTTP exceptions including authorization errors."""
    # Log based on status code
    if exc.status_code == 403:
        logger.warning(
            f"Authorization failure: {request.url.path} - User attempted to access forbidden resource"
        )
    elif exc.status_code >= 500:
        logger.error(f"HTTP error {exc.status_code}: {request.url.path} - {exc.detail}")
    else:
        logger.info(f"HTTP {exc.status_code}: {request.url.path} - {exc.detail}")
    
    # Map status codes to error codes
    error_code_map = {
        404: "NOT_FOUND",
        403: "FORBIDDEN",
        401: "UNAUTHORIZED",
        422: "VALIDATION_ERROR",
        400: "BAD_REQUEST",
    }
    
    error_code = error_code_map.get(exc.status_code, f"HTTP_{exc.status_code}")
    
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": exc.detail,
            "error_code": error_code
        },
        headers=exc.headers,  # e.g. Retry-After on 429/503
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Handle Pydantic validation errors, logging billing validation failures to the audit log."""
    logger.warning(f"Validation error: {request.url.path} - {exc.errors()}")

    # Log billing endpoint validation failures to the audit logger
    if request.url.path.startswith("/api/billing/"):
        try:
            from app.services.billing_audit_logger import log_billing_event
            from app.database import async_session_maker

            error_fields = ", ".join(
                ".".join(str(loc) for loc in e.get("loc", []))
                for e in exc.errors()
            )
            async with async_session_maker() as audit_session:
                await log_billing_event(
                    audit_session,
                    user_id=None,
                    operation="validation_failed",
                    outcome="failure",
                    details=f"Input validation failed on {request.method} {request.url.path}: {error_fields}",
                )
                await audit_session.commit()
        except Exception:
            logger.error("Failed to write billing validation audit log", exc_info=True)

    return JSONResponse(
        status_code=422,
        content={
            # jsonable_encoder: custom validators put the raised exception object
            # in each error's ctx, which JSONResponse can't serialize as-is.
            "detail": jsonable_encoder(exc.errors()),
            "error_code": "VALIDATION_ERROR",
        },
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Handle all unhandled exceptions."""
    # Safely get error message without triggering lazy loading
    try:
        error_message = str(exc)
    except Exception:
        error_message = "Error message unavailable"
    
    # Log the full exception with stack trace
    logger.error(
        f"Unhandled exception: {request.url.path}",
        exc_info=True,
        extra={
            "method": request.method,
            "url": str(request.url),
            "client": request.client.host if request.client else None
        }
    )
    
    if settings.debug:
        # In debug mode, return detailed error information
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Internal server error",
                "error_code": "INTERNAL_ERROR",
                "error_type": type(exc).__name__,
                "error_message": error_message
            }
        )
    else:
        # In production, return generic error message
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Internal server error",
                "error_code": "INTERNAL_ERROR"
            }
        )


if __name__ == "__main__":
    import uvicorn
    
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
    )
