"""GET /metrics for Prometheus. See docs/metrics.md."""
import secrets

from fastapi import APIRouter, Header, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST

from app.admin_auth import PUBLIC_EDGE_HEADER
from app.config import Settings
from app.metrics import render

router = APIRouter()
settings = Settings()


@router.get("/metrics", include_in_schema=False)
def get_metrics(request: Request, authorization: str = Header(default="")) -> Response:
    """The Cloudflare tunnel publishes this port, so every refusal is a 404."""
    if (
        PUBLIC_EDGE_HEADER in request.headers
        or not settings.metrics_token
        or not secrets.compare_digest(
            authorization.encode(), f"Bearer {settings.metrics_token}".encode()
        )
    ):
        raise HTTPException(status_code=404, detail="Not Found")
    return Response(render(), media_type=CONTENT_TYPE_LATEST)
