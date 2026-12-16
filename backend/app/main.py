"""FastAPI application entrypoint.

Run with ``uvicorn app.main:app --reload`` or ``leadforge serve``.
"""

from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import metrics
from app.api.deps import get_db, require_api_key
from app.api.ratelimit import RateLimiter, caller_key
from app.api.routes import router
from app.config import get_settings

logger = logging.getLogger("leadforge")

settings = get_settings()

app = FastAPI(
    title=f"{settings.app_name} API",
    version="0.1.0",
    description=(
        "Self-hosted company and professional contact discovery. "
        "All discovered data carries evidence; contact classifications are "
        "never upgraded without a real verification check."
    ),
)

origins = [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["http://localhost:3000"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
app.state.rate_limiter = RateLimiter(settings.api_rate_limit_per_minute)


def _supplied_key(request: Request) -> str | None:
    key = request.headers.get("x-api-key")
    if key:
        return key
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth.split(" ", 1)[1].strip()
    return None


@app.middleware("http")
async def api_rate_limit_and_metrics(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path != "/api/health":
        limiter: RateLimiter = request.app.state.rate_limiter
        host = request.client.host if request.client else None
        expected_key = get_settings().admin_api_key
        allowed, retry_after = limiter.allow(caller_key(_supplied_key(request), host, expected_key))
        if not allowed:
            metrics.inc("leadforge_http_requests_total", method=request.method)
            metrics.inc("leadforge_http_responses_total", status="429")
            return JSONResponse(
                status_code=429,
                content={"detail": "rate limit exceeded"},
                headers={"Retry-After": str(retry_after)},
            )
    response = await call_next(request)
    metrics.inc("leadforge_http_requests_total", method=request.method)
    metrics.inc("leadforge_http_responses_total", status=str(response.status_code))
    return response


@app.get("/metrics", include_in_schema=False)
def metrics_endpoint(db=Depends(get_db), _: None = Depends(require_api_key)) -> Response:
    """Prometheus scrape endpoint (operational counters and gauges, no PII)."""
    return Response(
        content=metrics.render(db),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@app.get("/", include_in_schema=False)
def root() -> dict:
    return {
        "name": settings.app_name,
        "version": "0.1.0",
        "environment": settings.environment,
        "docs": "/docs",
        "health": "/api/health",
    }


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict:
    return {"status": "ok"}
