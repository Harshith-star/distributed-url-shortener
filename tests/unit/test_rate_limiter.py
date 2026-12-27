"""Sliding window algorithm, policies and client IP resolution."""

import asyncio

import pytest
from starlette.requests import Request

from app.core.config import Settings, parse_rate, settings
from app.core.rate_limit_policies import build_login_account_rules, build_rules, resolve_policy
from app.core.rate_limiter import RateLimitRule, SlidingWindowRateLimiter
from app.utils.request_parser import get_client_ip, rate_limit_ip


@pytest.fixture
def limiter(limiter_redis) -> SlidingWindowRateLimiter:
    return SlidingWindowRateLimiter(limiter_redis)


class TestSlidingWindow:
    async def test_allows_up_to_limit_then_rejects(self, limiter):
        rules = [RateLimitRule("a", "3/60")]
        results = [await limiter.hit(rules) for _ in range(4)]
        assert [r.allowed for r in results] == [True, True, True, False]
        assert [r.remaining for r in results] == [2, 1, 0, 0]
        assert 59 <= int(results[-1].headers["Retry-After"]) <= 60
        assert "Retry-After" not in results[0].headers

    async def test_window_slides_instead_of_resetting(self, limiter):
        """Slots free up one by one as each request ages out, not all at once."""
        rules = [RateLimitRule("a", "2/2")]
        assert (await limiter.hit(rules)).allowed  # t=0
        await asyncio.sleep(1.2)
        assert (await limiter.hit(rules)).allowed  # t=1.2
        assert not (await limiter.hit(rules)).allowed
        await asyncio.sleep(1.0)  # t=2.2: only the first request has expired
        assert (await limiter.hit(rules)).allowed
        assert not (await limiter.hit(rules)).allowed

    async def test_rejected_requests_are_not_stored(self, limiter, limiter_redis):
        rules = [RateLimitRule("a", "2/60")]
        for _ in range(20):
            await limiter.hit(rules)
        assert await limiter_redis.zcard("ratelimit:a") == 2

    async def test_key_expires_with_window(self, limiter, limiter_redis):
        await limiter.hit([RateLimitRule("a", "5/1")])
        assert 0 < await limiter_redis.pttl("ratelimit:a") <= 1000
        await asyncio.sleep(1.1)
        assert not await limiter_redis.exists("ratelimit:a")

    async def test_concurrent_requests_never_exceed_limit(self, limiter):
        rules = [RateLimitRule("a", "25/60"), RateLimitRule("b", "40/60")]
        results = await asyncio.gather(*(limiter.hit(rules) for _ in range(100)))
        assert sum(r.allowed for r in results) == 25

    async def test_rejection_by_one_bucket_leaves_others_untouched(self, limiter, limiter_redis):
        rules = [RateLimitRule("ip", "10/60"), RateLimitRule("user", "1/60")]
        for _ in range(5):
            await limiter.hit(rules)
        assert await limiter_redis.zcard("ratelimit:ip") == 1

    async def test_retry_after_uses_slowest_exhausted_bucket(self, limiter):
        rules = [RateLimitRule("short", "1/10"), RateLimitRule("long", "1/100")]
        await limiter.hit(rules)
        result = await limiter.hit(rules)
        assert result.reset_seconds > 90

    async def test_lowered_limit_reports_correct_wait(self, limiter):
        for _ in range(3):
            await limiter.hit([RateLimitRule("a", "3/3")])
            await asyncio.sleep(0.5)
        # Limit is now 1, so all three must expire; the newest is ~0.5s old.
        result = await limiter.hit([RateLimitRule("a", "1/3")])
        assert not result.allowed
        assert result.reset_seconds == 3

    async def test_release_gives_slot_back(self, limiter):
        rules = [RateLimitRule("a", "1/60")]
        result = await limiter.hit(rules)
        await limiter.release(rules, result.request_id)
        assert (await limiter.hit(rules)).allowed


class TestPolicies:
    @pytest.mark.parametrize(
        ("method", "path", "policy"),
        [
            ("POST", "/api/v1/auth/login", "login"),
            ("POST", "/api/v1/auth/login/", "login"),
            ("POST", "/api/v1/auth/register", "register"),
            ("POST", "/api/v1/auth/refresh", "refresh"),
            ("POST", "/api/v1/urls/", "url_create"),
            ("GET", "/api/v1/urls/", "general"),
            ("DELETE", "/api/v1/urls/abc", "url_delete"),
            ("GET", "/api/v1/analytics/top/urls", "analytics"),
            ("GET", "/aB3cD4eF", "redirect"),
            ("GET", "/", "general"),
        ],
    )
    def test_resolve_policy(self, method, path, policy):
        assert resolve_policy(method, path) == policy

    def test_anonymous_and_authenticated_use_separate_ip_buckets(self):
        anonymous = build_rules("url_create", "1.1.1.1", None)
        signed_in = build_rules("url_create", "1.1.1.1", "u1")
        assert [r.bucket for r in anonymous] == ["general:ip:1.1.1.1"]
        assert [r.bucket for r in signed_in] == [
            "authenticated:ip:1.1.1.1", "general:user:u1", "url_create:user:u1",
        ]

    def test_account_identifier_is_normalized_and_hashed(self):
        a = build_login_account_rules("User@Example.com ", "1.1.1.1")
        b = build_login_account_rules("user@example.com", "1.1.1.1")
        assert a == b
        assert "example" not in a[0].key

    @pytest.mark.parametrize("rate", ["", "5", "0/60", "5/0", "a/b", "1/2/3"])
    def test_invalid_rate_is_rejected(self, rate):
        with pytest.raises(ValueError):
            parse_rate(rate)
        with pytest.raises(ValueError):
            Settings(RATE_LIMIT_USER=rate)


def _request(peer: str, *forwarded: str) -> Request:
    headers = [(b"x-forwarded-for", value.encode()) for value in forwarded]
    return Request({"type": "http", "client": (peer, 1), "headers": headers})


class TestClientIP:
    def test_forwarded_header_ignored_from_untrusted_peer(self):
        assert get_client_ip(_request("9.9.9.9", "1.2.3.4")) == "9.9.9.9"

    @pytest.mark.parametrize(
        ("forwarded", "expected"),
        [
            (["1.2.3.4"], "1.2.3.4"),
            (["6.6.6.6, 1.2.3.4"], "1.2.3.4"),  # Left part was sent by the client
            (["6.6.6.6", "1.2.3.4, 10.0.0.2"], "1.2.3.4"),  # Second proxy skipped
            (["garbage"], "10.0.0.1"),
            ([], "10.0.0.1"),
        ],
    )
    def test_trusted_proxy(self, monkeypatch, forwarded, expected):
        monkeypatch.setattr(settings, "TRUSTED_PROXIES", "10.0.0.0/8")
        assert get_client_ip(_request("10.0.0.1", *forwarded)) == expected

    def test_ipv6_is_limited_by_prefix(self):
        assert rate_limit_ip("2001:db8::1") == rate_limit_ip("2001:db8::ffff:1")
        assert rate_limit_ip("2001:db8::1") != rate_limit_ip("2001:db8:0:1::1")
        assert rate_limit_ip("::ffff:1.2.3.4") == "1.2.3.4"
