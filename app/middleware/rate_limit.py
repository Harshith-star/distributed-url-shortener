"""
Rate limiting middleware (Redis sliding window log).

Every request passes the IP buckets of its policy; requests carrying a valid
access token must also pass the buckets of that user. See
app/core/rate_limit_policies.py for the policies and app/core/rate_limiter.py
for the algorithm.

WHY HERE AND NOT IN A ROUTE DEPENDENCY?
Checking IP and user buckets together keeps the decision atomic, and an
over-limit request is rejected before it costs a PostgreSQL query. The user ID
is the `sub` claim of a token whose signature and expiry were verified by the
same decode_token() the auth flow uses. It is never read from client input.
"""

from uuid import UUID

from fastapi import Request, status
from jose import JWTError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.core.logging import get_logger
from app.core.rate_limit_policies import build_rules, is_fail_closed, resolve_policy
from app.core.rate_limiter import get_rate_limiter
from app.core.security import decode_token
from app.utils.request_parser import get_client_ip, rate_limit_ip

logger = get_logger(__name__)

RATE_LIMIT_MESSAGE = "Rate limit exceeded. Please slow down."
UNAVAILABLE_MESSAGE = "Service temporarily unavailable. Please try again shortly."


def _get_verified_user_id(request: Request) -> str | None:
    """User ID from a valid access token; None means treat as anonymous."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    try:
        payload = decode_token(token.strip())
        if payload.get("type") != "access":
            return None
        return str(UUID(payload["sub"]))
    except (JWTError, KeyError, ValueError, TypeError, AttributeError):
        return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Applies to all routes except health checks and API docs."""

    EXCLUDED_PATHS = {"/health", "/health/ready", "/docs", "/redoc", "/openapi.json"}

    async def dispatch(self, request: Request, call_next):
        if request.url.path in self.EXCLUDED_PATHS:
            return await call_next(request)

        policy = resolve_policy(request.method, request.url.path)
        rules = build_rules(
            policy,
            ip=rate_limit_ip(get_client_ip(request)),
            user_id=_get_verified_user_id(request),
        )

        # Only the limiter call is guarded: an exception raised by the route
        # must never be mistaken for a Redis failure and run the request again.
        try:
            limiter = await get_rate_limiter()
            result = await limiter.hit(rules)
        except Exception as exc:
            fail_closed = is_fail_closed(policy)
            # Type only: Redis error messages can contain connection details.
            logger.error(
                "Rate limiter unavailable",
                policy=policy,
                action="reject" if fail_closed else "allow",
                error_type=type(exc).__name__,
            )
            if fail_closed:
                return JSONResponse(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    content={"success": False, "error": UNAVAILABLE_MESSAGE},
                    headers={"Retry-After": "5"},
                )
            return await call_next(request)

        if not result.allowed:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"success": False, "error": RATE_LIMIT_MESSAGE},
                headers=result.headers,
            )

        response = await call_next(request)
        for name, value in result.headers.items():
            # Keep headers of a stricter limit applied further in (login).
            response.headers.setdefault(name, value)
        return response
