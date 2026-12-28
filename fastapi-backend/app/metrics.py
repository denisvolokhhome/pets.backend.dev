"""Prometheus metrics: what is counted and how it is rendered. See docs/metrics.md."""
import os
import re
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal, get_args

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.multiprocess import MultiProcessCollector, mark_process_dead
from sqlalchemy import event

from app.models.message import Message

registry = CollectorRegistry()

# ── HTTP (app/middleware/metrics.py) ───────────────────────────────

HTTP_REQUESTS = Counter(
    "breedly_http_requests_total", "HTTP requests by route template and status code",
    ["method", "route", "status"], registry=registry,
)
HTTP_DURATION = Histogram(
    "breedly_http_request_duration_seconds", "Time until the response was fully sent",
    ["method", "route"], registry=registry,
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
HTTP_IN_PROGRESS = Gauge(
    "breedly_http_requests_in_progress", "HTTP requests being handled right now",
    registry=registry, multiprocess_mode="livesum",
)

# ── Application events ─────────────────────────────────────────────

EmailKind = Literal["verification", "support", "message", "other"]
EMAILS = Counter(
    "breedly_emails_total", "Emails by kind and result", ["kind", "result"], registry=registry,
)
# Start every series at 0, otherwise increase() misses the first event
for _kind in get_args(EmailKind):
    for _result in ("success", "failure"):
        EMAILS.labels(_kind, _result)

SIGNUPS = Counter("breedly_signups_total", "Accounts created", registry=registry)
SUPPORT_REQUESTS = Counter(
    "breedly_support_requests_total", "Support requests created", registry=registry,
)
MESSAGES = Counter(
    "breedly_messages_total", "Messages saved, support threads included", registry=registry,
)


@event.listens_for(Message, "after_insert")
def _count_message(mapper: Any, connection: Any, target: Message) -> None:
    # Messages are created in several places; the insert is the one point they share
    MESSAGES.inc()


# ── Rendering ──────────────────────────────────────────────────────
# With several workers each one writes its numbers to files in PROMETHEUS_MULTIPROC_DIR, and
# whichever worker gets the scrape adds them up. Without that variable: this process only.

def _multiproc_dir() -> str | None:
    return os.environ.get("PROMETHEUS_MULTIPROC_DIR")


def render() -> bytes:
    """All metrics in the Prometheus text format."""
    if not _multiproc_dir():
        return generate_latest(registry)
    merged = CollectorRegistry()
    MultiProcessCollector(merged)
    return generate_latest(merged)


def forget_dead_workers() -> None:
    """Drop the in-progress gauge of crashed workers; the requests they were handling never end.

    Called when a worker starts, because uvicorn has no hook for a worker's death.
    """
    directory = _multiproc_dir()
    if not directory:
        return
    for file in Path(directory).glob("gauge_live*_*.db"):
        pid = int(re.search(r"_(\d+)\.db$", file.name)[1])
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            with suppress(FileNotFoundError):  # another starting worker removed it first
                mark_process_dead(pid)
