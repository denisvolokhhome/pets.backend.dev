"""The API docs are public everywhere except production (ENABLE_API_DOCS overrides)."""
import json
import os
import subprocess
import sys

import pytest

# FastAPI registers the docs routes when the app is created, so each case needs a fresh process
SCRIPT = """
import json
from fastapi.testclient import TestClient
from app.main import app
client = TestClient(app)
paths = ["/api/docs", "/api/redoc", "/api/openapi.json", "/docs/oauth2-redirect",
         "/docs", "/redoc", "/openapi.json"]
print(json.dumps([{p: client.get(p).status_code for p in paths}, client.get("/").json()]))
"""


def _fetch(**env: str) -> tuple[dict[str, int], dict]:
    base = {k: v for k, v in os.environ.items() if k not in ("ENVIRONMENT", "ENABLE_API_DOCS")}
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT], env={**base, **env}, capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout.splitlines()[-1])


@pytest.mark.parametrize("env", [
    {"ENVIRONMENT": "production"},
    {"ENVIRONMENT": "production", "ENABLE_API_DOCS": ""},
    {"ENVIRONMENT": "development", "ENABLE_API_DOCS": "false"},
])
def test_docs_off(env):
    statuses, root = _fetch(**env)
    assert set(statuses.values()) == {404}
    assert "docs" not in root


@pytest.mark.parametrize("env", [
    {},
    {"ENVIRONMENT": "development"},
    {"ENVIRONMENT": "production", "ENABLE_API_DOCS": "true"},
])
def test_docs_on(env):
    statuses, root = _fetch(**env)
    assert statuses["/api/docs"] == statuses["/api/redoc"] == statuses["/api/openapi.json"] == 200
    assert root["docs"] == "/api/docs"
