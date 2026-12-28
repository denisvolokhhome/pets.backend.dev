"""Request metrics middleware (pure ASGI)."""
import time

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.metrics import HTTP_DURATION, HTTP_IN_PROGRESS, HTTP_REQUESTS

EXCLUDED_PATHS = {"/health", "/metrics"}
KNOWN_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}


def _route(scope: Scope) -> str:
    """Route template, set on the scope by FastAPI's router. Raw paths would create endless series."""
    route = scope.get("route")
    # Newer FastAPI versions leave the include_router() prefix out of route.path; the full path is
    # in this private context. tests/integration/test_metrics.py fails if a new version moves it.
    context = scope.get("fastapi", {}).get("effective_route_context")
    if context is not None and context.original_route is route:
        route = context
    return getattr(route, "path", None) or "unmatched"


class MetricsMiddleware:
    """Counts and times every request except health checks and scrapes."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXCLUDED_PATHS:
            await self.app(scope, receive, send)
            return

        method = scope["method"] if scope["method"] in KNOWN_METHODS else "OTHER"
        status = 500  # an unhandled exception becomes a 500 outside this middleware
        finished = False
        start = time.perf_counter()
        HTTP_IN_PROGRESS.inc()

        def finish() -> None:
            nonlocal finished
            if finished:
                return
            finished = True
            HTTP_IN_PROGRESS.dec()
            HTTP_REQUESTS.labels(method, _route(scope), str(status)).inc()
            HTTP_DURATION.labels(method, _route(scope)).observe(time.perf_counter() - start)

        async def send_with_metrics(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            # Not when the app returns: background tasks (e.g. support emails) run before that
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                finish()

        try:
            await self.app(scope, receive, send_with_metrics)
        finally:
            finish()
