"""
FastAPI application entry point.

APPLICATION FACTORY PATTERN:
create_app() returns the configured FastAPI instance.
This enables clean testing (fresh app per test) and multiple environments.

ROUTE REGISTRATION ORDER (critical!):
FastAPI checks routes in the order they are registered.
- /health, /health/ready → registered first (explicit paths win)
- /api/v1/* → registered second (prefixed, no conflict)
- /{slug} → registered LAST (catch-all; must not shadow other routes)
"""

from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router
from app.api.v1.endpoints.redirect import router as redirect_router
from app.core.config import settings
from app.core.logging import configure_logging, get_logger
from app.core.redis import close_redis_pool, get_redis_pool
from app.exceptions.handlers import register_exception_handlers
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.request_id import RequestIDMiddleware

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """App lifespan: startup → yield → shutdown."""
    configure_logging(settings.ENVIRONMENT)
    logger.info(
        "Starting URL Shortener",
        environment=settings.ENVIRONMENT,
        base_url=settings.BASE_URL,
    )
    try:
        redis = await get_redis_pool()
        await redis.ping()
        logger.info("Redis connection established")
    except Exception as e:
        logger.error("Redis connection failed", error=str(e))

    yield

    logger.info("Shutting down URL Shortener")
    await close_redis_pool()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="URL Shortener API",
        description=(
            "Production-grade distributed URL shortener built with FastAPI, "
            "PostgreSQL, Redis, and NanoID. "
            "Features: JWT auth, rate limiting, analytics, caching."
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # ── Middleware ────────────────────────────────────────────────────────────
    # Last added runs first: RequestID → CORS → RateLimit. CORS must wrap the
    # rate limiter so browsers can read 429s and preflights use no quota.
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS_LIST,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
            "X-Request-ID",
        ],
    )
    app.add_middleware(RequestIDMiddleware)

    # ── Exception Handlers ────────────────────────────────────────────────────
    register_exception_handlers(app)

    # ── Health routes (registered FIRST — must not be shadowed by /{slug}) ───
    @app.get("/health", tags=["Health"], summary="Liveness probe")
    async def health_check():
        """K8s liveness probe — returns 200 if the app is alive."""
        return JSONResponse(
            content={
                "status": "healthy",
                "version": "1.0.0",
                "environment": settings.ENVIRONMENT,
            }
        )

    @app.get("/health/ready", tags=["Health"], summary="Readiness probe")
    async def readiness_check():
        """K8s readiness probe — returns 200 only when Redis is reachable."""
        try:
            redis = await get_redis_pool()
            await redis.ping()
            redis_ok = True
        except Exception:
            redis_ok = False

        return JSONResponse(
            status_code=200 if redis_ok else 503,
            content={
                "status": "ready" if redis_ok else "not_ready",
                "redis": "ok" if redis_ok else "error",
            },
        )

    # ── API routes (/api/v1/*) ───────────────────────────────────────────────
    app.include_router(api_router)

    # ── Redirect catch-all (MUST be last — /{slug} matches everything) ───────
    app.include_router(redirect_router)

    return app


app = create_app()
