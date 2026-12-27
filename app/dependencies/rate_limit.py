"""Rate limiting that depends on the request body."""

from collections.abc import AsyncGenerator

from fastapi import Request

from app.core.logging import get_logger
from app.core.rate_limit_policies import LOGIN, build_login_account_rules, is_fail_closed
from app.core.rate_limiter import get_rate_limiter
from app.exceptions.url_exceptions import (
    RateLimiterUnavailableException,
    RateLimitExceededException,
)
from app.schemas.auth import LoginRequest
from app.utils.request_parser import get_client_ip, rate_limit_ip

logger = get_logger(__name__)


async def limit_login_attempts(
    request: Request, data: LoginRequest
) -> AsyncGenerator[None, None]:
    """
    Limit failed logins per account.

    A slot is reserved before the password check, so parallel guesses cannot
    slip through, and given back on success, so only failures count.
    """
    rules = build_login_account_rules(data.email, rate_limit_ip(get_client_ip(request)))

    try:
        limiter = await get_rate_limiter()
        result = await limiter.hit(rules)
    except Exception as exc:
        fail_closed = is_fail_closed(LOGIN)
        logger.error(
            "Login attempt limiter unavailable",
            action="reject" if fail_closed else "allow",
            error_type=type(exc).__name__,
        )
        if fail_closed:
            raise RateLimiterUnavailableException()
        yield
        return

    if not result.allowed:
        raise RateLimitExceededException(
            "Too many failed login attempts. Please try again later.",
            headers=result.headers,
        )

    yield  # A failed login raises here, which leaves the attempt recorded.

    try:
        await limiter.release(rules, result.request_id)
    except Exception as exc:
        logger.error("Could not release login attempt", error_type=type(exc).__name__)
