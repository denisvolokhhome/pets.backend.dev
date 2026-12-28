"""GET /metrics: access rules, HTTP metrics and application counters."""
import os
import subprocess
import sys
import uuid

import pytest
from fastapi import BackgroundTasks, FastAPI
from fastapi.responses import StreamingResponse
from httpx import ASGITransport, AsyncClient

from app import metrics
from app.config import Settings
from app.main import app
from app.middleware.metrics import MetricsMiddleware
from app.routers import metrics as metrics_router
from app.services import email_service as email_module

TOKEN = "scrape-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
REQUESTS = "breedly_http_requests_total"
DURATION_COUNT = "breedly_http_request_duration_seconds_count"
IN_PROGRESS = "breedly_http_requests_in_progress"
EMAILS = "breedly_emails_total"


def value(name: str, **labels) -> float:
    return metrics.registry.get_sample_value(name, labels) or 0


def client_for(asgi_app) -> AsyncClient:
    transport = ASGITransport(app=asgi_app, raise_app_exceptions=False)
    return AsyncClient(transport=transport, base_url="http://test")


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setattr(metrics_router.settings, "metrics_token", TOKEN)


# ── Access ─────────────────────────────────────────────────────────

async def test_scrape_with_token(token):
    async with client_for(app) as client:
        response = await client.get("/metrics", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE breedly_http_requests_total counter" in response.text


@pytest.mark.parametrize("headers", [
    {},
    {"Authorization": "Bearer wrong"},
    {"Authorization": TOKEN},
    {"Authorization": "Bearer \u00e9".encode("latin-1")},
    {**AUTH, "CF-Connecting-IP": "203.0.113.7"},
])
async def test_refused_requests_get_404(token, headers):
    async with client_for(app) as client:
        response = await client.get("/metrics", headers=headers)
    assert response.status_code == 404
    assert "breedly_" not in response.text


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer "}, {"Authorization": "Bearer"}])
async def test_off_without_a_configured_token(monkeypatch, headers):
    monkeypatch.setattr(metrics_router.settings, "metrics_token", "")
    async with client_for(app) as client:
        assert (await client.get("/metrics", headers=headers)).status_code == 404


def test_not_in_openapi_schema():
    assert "/metrics" not in app.openapi()["paths"]


# ── HTTP metrics ───────────────────────────────────────────────────

async def test_route_label_is_the_template(async_client, token):
    pet_id = uuid.uuid4()
    labels = {"method": "GET", "route": "/api/pets/{pet_id}"}
    requests, timed = value(REQUESTS, **labels, status="404"), value(DURATION_COUNT, **labels)

    assert (await async_client.get(f"/api/pets/{pet_id}?q=secret")).status_code == 404

    assert value(REQUESTS, **labels, status="404") == requests + 1
    assert value(DURATION_COUNT, **labels) == timed + 1
    text = (await async_client.get("/metrics", headers=AUTH)).text
    assert 'route="/api/pets/{pet_id}"' in text
    assert str(pet_id) not in text and "secret" not in text


async def test_route_label_includes_the_router_prefix():
    labels = {"method": "GET", "route": "/api/auth/jwt/login", "status": "405"}
    before = value(REQUESTS, **labels)
    async with client_for(app) as client:
        assert (await client.get("/api/auth/jwt/login")).status_code == 405
    assert value(REQUESTS, **labels) == before + 1


async def test_unknown_paths_and_methods_share_one_series():
    labels = {"method": "OTHER", "route": "unmatched", "status": "404"}
    before = value(REQUESTS, **labels)
    async with client_for(app) as client:
        await client.request("BREW", f"/{uuid.uuid4()}")
        await client.request("STEEP", f"/{uuid.uuid4()}")
    assert value(REQUESTS, **labels) == before + 2


async def test_health_and_metrics_are_not_counted(token):
    async with client_for(app) as client:
        await client.get("/health")
        await client.get("/metrics")
        text = (await client.get("/metrics", headers=AUTH)).text
    assert 'route="/health"' not in text
    assert 'route="/metrics"' not in text


@pytest.fixture
def small_app() -> FastAPI:
    small = FastAPI()
    small.add_middleware(MetricsMiddleware)
    small.state.in_progress = []

    @small.get("/small/boom")
    async def boom():
        raise RuntimeError("boom")

    @small.get("/small/background")
    async def background(tasks: BackgroundTasks):
        # Runs after the response was sent, when the request must already be recorded
        tasks.add_task(lambda: small.state.in_progress.append(value(IN_PROGRESS)))
        small.state.in_progress.append(value(IN_PROGRESS))
        return {}

    @small.get("/small/stream")
    async def stream():
        async def chunks():
            yield b"a"
            small.state.in_progress.append(value(IN_PROGRESS))
            yield b"b"
        return StreamingResponse(chunks())

    return small


async def test_unhandled_exception_counts_as_500(small_app):
    labels = {"method": "GET", "route": "/small/boom", "status": "500"}
    before, in_progress = value(REQUESTS, **labels), value(IN_PROGRESS)
    async with client_for(small_app) as client:
        assert (await client.get("/small/boom")).status_code == 500
    assert value(REQUESTS, **labels) == before + 1
    assert value(IN_PROGRESS) == in_progress


async def test_request_ends_with_its_response(small_app):
    idle = value(IN_PROGRESS)
    async with client_for(small_app) as client:
        await client.get("/small/background")
        assert small_app.state.in_progress == [idle + 1, idle]
        small_app.state.in_progress.clear()
        await client.get("/small/stream")
        assert small_app.state.in_progress == [idle + 1]
    assert value(IN_PROGRESS) == idle


# ── Application counters ───────────────────────────────────────────

@pytest.fixture
def smtp(monkeypatch):
    """A configured EmailService whose SMTP call can be told to fail."""
    class Smtp:
        error = None

        async def send(self, *args, **kwargs):
            if self.error:
                raise self.error

    fake = Smtp()
    monkeypatch.setattr(email_module.aiosmtplib, "send", fake.send)
    fake.service = email_module.EmailService(Settings(smtp_host="smtp.test", smtp_user="u"))
    return fake


async def test_emails_are_counted_by_kind_and_result(smtp):
    sent = value(EMAILS, kind="verification", result="success")
    failed = value(EMAILS, kind="other", result="failure")

    assert await smtp.service.send_verification("a@example.com", "t", "A", "http://f")
    smtp.error = OSError("down")
    assert not await smtp.service.send_welcome("a@example.com", "A")
    smtp.service.host = ""  # SMTP not configured: nobody got the email either
    assert not await smtp.service.send_welcome("a@example.com", "A")

    assert value(EMAILS, kind="verification", result="success") == sent + 1
    assert value(EMAILS, kind="other", result="failure") == failed + 2


async def test_support_request_counts_request_and_message(async_client, monkeypatch):
    kinds = []

    async def fake_send_email(self, *, kind="other", **kwargs):
        kinds.append(kind)
        return True

    monkeypatch.setattr(email_module.EmailService, "send_email", fake_send_email)
    requests, messages = value("breedly_support_requests_total"), value("breedly_messages_total")
    response = await async_client.post("/api/support/requests", json={"message": "Please help me"})
    assert response.status_code == 201
    assert value("breedly_support_requests_total") == requests + 1
    assert value("breedly_messages_total") == messages + 1
    assert kinds == ["support", "support"]


async def test_signup_is_counted(unauthenticated_client):
    before = value("breedly_signups_total")
    response = await unauthenticated_client.post("/api/auth/register", json={
        "email": "metrics@example.com", "password": "Passw0rd123",
    })
    assert response.status_code == 201
    assert value("breedly_signups_total") == before + 1


# ── Several workers ────────────────────────────────────────────────

def _run(code: str, directory) -> str:
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(directory)}
    return subprocess.run(
        [sys.executable, "-c", f"from app import metrics as m\n{code}"],
        env=env, capture_output=True, text=True, check=True,
    ).stdout


def test_workers_are_added_up_and_dead_ones_leave_the_gauge(tmp_path):
    worker = "m.SIGNUPS.inc(); m.HTTP_IN_PROGRESS.inc()"
    _run(worker, tmp_path)
    _run(worker, tmp_path)
    output = _run("print(m.render().decode())", tmp_path)
    assert "breedly_signups_total 2.0" in output
    assert "breedly_http_requests_in_progress 2.0" in output

    output = _run("m.forget_dead_workers(); print(m.render().decode())", tmp_path)
    assert "breedly_signups_total 2.0" in output
    assert "breedly_http_requests_in_progress 0.0" in output
