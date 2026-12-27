"""
Endpoint-specific rate limit policies.

Maps a request to the buckets it must pass. All numbers come from Settings.

Policies with their own IP bucket (login, register, refresh, redirect) are
independent of general API traffic: exhausting the API quota of an IP never
blocks someone behind it from logging in.
"""

import hashlib
import re
import unicodedata

from app.core.config import settings
from app.core.rate_limiter import RateLimitRule

LOGIN = "login"
REGISTER = "register"
REFRESH = "refresh"
URL_CREATE = "url_create"
URL_DELETE = "url_delete"
ANALYTICS = "analytics"
REDIRECT = "redirect"
GENERAL = "general"

_ROUTES = [
    (LOGIN, "POST", re.compile(r"/api/v1/auth/login")),
    (REGISTER, "POST", re.compile(r"/api/v1/auth/register")),
    (REFRESH, "POST", re.compile(r"/api/v1/auth/refresh")),
    (URL_CREATE, "POST", re.compile(r"/api/v1/urls")),
    (URL_DELETE, "DELETE", re.compile(r"/api/v1/urls/[^/]+")),
    (ANALYTICS, "GET", re.compile(r"/api/v1/analytics/.+")),
    (REDIRECT, "GET", re.compile(r"/[^/]+")),
]

_unknown = set(filter(None, settings.RATE_LIMIT_FAIL_CLOSED_LIST)) - {
    GENERAL, *(policy for policy, _, _ in _ROUTES)
}
if _unknown:
    # A typo here would silently turn fail-closed off, so refuse to start.
    raise ValueError(f"Unknown policies in RATE_LIMIT_FAIL_CLOSED: {sorted(_unknown)}")


def resolve_policy(method: str, path: str) -> str:
    path = path.rstrip("/")
    for policy, policy_method, pattern in _ROUTES:
        if method == policy_method and pattern.fullmatch(path):
            return policy
    return GENERAL


def build_rules(policy: str, ip: str, user_id: str | None) -> list[RateLimitRule]:
    """Return every bucket the request has to pass."""
    own_ip_rate = {
        LOGIN: settings.RATE_LIMIT_LOGIN_IP,
        REGISTER: settings.RATE_LIMIT_REGISTER_IP,
        REFRESH: settings.RATE_LIMIT_REFRESH_IP,
        REDIRECT: settings.RATE_LIMIT_REDIRECT_IP,
    }.get(policy)
    if own_ip_rate:
        return [RateLimitRule(f"{policy}:ip:{ip}", own_ip_rate)]

    if user_id is None:
        return [
            RateLimitRule(
                f"{GENERAL}:ip:{ip}",
                f"{settings.RATE_LIMIT_REQUESTS}/{settings.RATE_LIMIT_WINDOW_SECONDS}",
            )
        ]

    # Signed-in traffic has its own, larger IP bucket so an office behind one
    # NAT address is governed mainly by per-user quotas.
    rules = [
        RateLimitRule(f"authenticated:ip:{ip}", settings.RATE_LIMIT_AUTHENTICATED_IP),
        RateLimitRule(f"{GENERAL}:user:{user_id}", settings.RATE_LIMIT_USER),
    ]
    user_rate = {
        URL_CREATE: settings.RATE_LIMIT_URL_CREATE_USER,
        URL_DELETE: settings.RATE_LIMIT_URL_DELETE_USER,
        ANALYTICS: settings.RATE_LIMIT_ANALYTICS_USER,
    }.get(policy)
    if user_rate:
        rules.append(RateLimitRule(f"{policy}:user:{user_id}", user_rate))
    return rules


def build_login_account_rules(email: str, ip: str) -> list[RateLimitRule]:
    """
    Failed-login buckets for one account.

    The tight bucket is per account AND IP, so an attacker elsewhere cannot use
    it to lock the owner out. The looser account-wide bucket catches guessing
    spread over many IPs. Emails are hashed to keep PII out of Redis.
    """
    normalized = unicodedata.normalize("NFKC", email).strip().casefold()
    account = hashlib.sha256(normalized.encode()).hexdigest()
    return [
        RateLimitRule(f"login:account_ip:{account}:{ip}", settings.RATE_LIMIT_LOGIN_ACCOUNT_IP),
        RateLimitRule(f"login:account:{account}", settings.RATE_LIMIT_LOGIN_ACCOUNT),
    ]


def is_fail_closed(policy: str) -> bool:
    return policy in settings.RATE_LIMIT_FAIL_CLOSED_LIST
