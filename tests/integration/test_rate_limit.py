"""Rate limiting through the HTTP stack."""

import asyncio
import uuid
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from redis.exceptions import ConnectionError as RedisConnectionError
from structlog.testing import capture_logs

from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import create_app

URLS = "/api/v1/urls/"
LOGIN = "/api/v1/auth/login"
ORIGIN = {"Origin": "http://localhost:3000"}


@pytest.fixture
def limits(monkeypatch):
    def _set(**values):
        for name, value in values.items():
            monkeypatch.setattr(settings, f"RATE_LIMIT_{name}", value)
    return _set


@pytest.fixture
def redis_down(client, monkeypatch):
    async def _fail():
        raise RedisConnectionError("redis://:s3cret@host refused")
    monkeypatch.setattr("app.core.rate_limiter.get_redis_pool", _fail)


async def _new_user(client: AsyncClient) -> dict:
    """Register and log in a user; returns credentials and auth headers."""
    name = uuid.uuid4().hex[:8]
    credentials = {"email": f"{name}@example.com", "password": "TestPass1"}
    response = await client.post(
        "/api/v1/auth/register", json={**credentials, "username": name}
    )
    assert response.status_code == 201, response.text
    token = (await client.post(LOGIN, json=credentials)).json()["access_token"]
    return {"credentials": credentials, "headers": {"Authorization": f"Bearer {token}"}}


async def _statuses(client, count, method="GET", url=URLS, **kwargs) -> list[int]:
    return [(await client.request(method, url, **kwargs)).status_code for _ in range(count)]


class TestIPLimit:
    async def test_anonymous_429_response_and_headers(self, client, limits):
        limits(REQUESTS=2)
        first = await client.get(URLS)
        assert first.status_code == 401
        assert first.headers["X-RateLimit-Limit"] == "2"
        assert first.headers["X-RateLimit-Remaining"] == "1"
        await client.get(URLS)
        response = await client.get(URLS)
        assert response.status_code == 429
        assert response.json() == {
            "success": False, "error": "Rate limit exceeded. Please slow down.",
        }
        assert response.headers["X-RateLimit-Remaining"] == "0"
        assert 1 <= int(response.headers["Retry-After"]) <= 60

    async def test_spoofed_forwarded_header_does_not_bypass(self, client, limits):
        limits(REQUESTS=2)
        statuses = [
            (await client.get(URLS, headers={"X-Forwarded-For": f"5.5.5.{i}"})).status_code
            for i in range(3)
        ]
        assert statuses == [401, 401, 429]

    async def test_invalid_and_expired_tokens_count_as_anonymous(self, client, limits):
        limits(REQUESTS=2)
        expired = create_access_token({"sub": str(uuid.uuid4())}, timedelta(seconds=-5))
        for token, expected in ((expired, 401), ("garbage", 401), (expired, 429)):
            response = await client.get(URLS, headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == expected

    async def test_shared_ip_ceiling_applies_to_signed_in_users(self, client, limits):
        limits(AUTHENTICATED_IP="3/60")
        a, b = await _new_user(client), await _new_user(client)
        assert await _statuses(client, 2, headers=a["headers"]) == [200, 200]
        assert await _statuses(client, 2, headers=b["headers"]) == [200, 429]

    async def test_cors_headers_on_429_and_preflight_is_free(self, client, limits):
        limits(REQUESTS=1)
        preflight = {**ORIGIN, "Access-Control-Request-Method": "GET"}
        assert await _statuses(client, 3, "OPTIONS", headers=preflight) == [200] * 3
        await client.get(URLS)
        response = await client.get(URLS, headers=ORIGIN)
        assert response.status_code == 429
        assert response.headers["access-control-allow-origin"] == ORIGIN["Origin"]
        assert "Retry-After" in response.headers["access-control-expose-headers"]

    async def test_redirects_have_their_own_bucket(self, client, limits):
        limits(REQUESTS=1, REDIRECT_IP="2/60")
        assert await _statuses(client, 2) == [401, 429]
        assert await _statuses(client, 3, url="/missing") == [404, 404, 429]

    async def test_health_is_never_limited(self, client, limits):
        limits(REQUESTS=1)
        assert await _statuses(client, 5, url="/health") == [200] * 5


class TestUserLimit:
    async def test_users_on_same_ip_have_independent_quotas(self, client, limits):
        limits(USER="2/60")
        a, b = await _new_user(client), await _new_user(client)
        assert await _statuses(client, 6, headers=a["headers"]) == [200] * 2 + [429] * 4
        assert await _statuses(client, 3, headers=b["headers"]) == [200, 200, 429]

    async def test_exhausted_user_does_not_drain_shared_ip(self, client, limits):
        limits(USER="2/60", AUTHENTICATED_IP="4/60")
        a, b = await _new_user(client), await _new_user(client)
        await _statuses(client, 10, headers=a["headers"])
        assert await _statuses(client, 2, headers=b["headers"]) == [200, 200]

    async def test_url_create_and_delete_have_own_quotas(self, client, limits):
        limits(URL_CREATE_USER="2/60", URL_DELETE_USER="1/60")
        headers = (await _new_user(client))["headers"]
        created = [
            await client.post(URLS, headers=headers, json={"long_url": f"https://e.com/{i}"})
            for i in range(3)
        ]
        assert [r.status_code for r in created] == [201, 201, 429]
        for response, expected in zip(created, (200, 429)):
            url = f"{URLS}{response.json()['slug']}"
            assert (await client.delete(url, headers=headers)).status_code == expected
        assert await _statuses(client, 1, headers=headers) == [200]

    async def test_analytics_has_own_quota(self, client, limits):
        limits(ANALYTICS_USER="1/60")
        headers = (await _new_user(client))["headers"]
        url = "/api/v1/analytics/top/urls"
        assert await _statuses(client, 2, url=url, headers=headers) == [200, 429]

    async def test_concurrent_requests_respect_quota(self, client, limits):
        """Rejected ones never reach the route, so accepted ones are countable."""
        limits(USER="5/60")
        token = create_access_token({"sub": str(uuid.uuid4())})
        headers = {"Authorization": f"Bearer {token}"}
        responses = await asyncio.gather(
            *(client.get("/api/v1/nothing/here", headers=headers) for _ in range(30))
        )
        statuses = [r.status_code for r in responses]
        assert statuses.count(404) == 5
        assert statuses.count(429) == 25


class TestLoginProtection:
    async def test_login_works_when_general_bucket_is_exhausted(self, client, limits):
        user = await _new_user(client)
        limits(REQUESTS=1)
        assert await _statuses(client, 2) == [401, 429]
        assert await _statuses(client, 1, "POST", LOGIN, json=user["credentials"]) == [200]

    async def test_failed_logins_lock_only_that_account(self, client, limits):
        limits(LOGIN_ACCOUNT_IP="2/60")
        a, b = await _new_user(client), await _new_user(client)
        wrong = {**a["credentials"], "password": "Wrong1234"}
        assert await _statuses(client, 3, "POST", LOGIN, json=wrong) == [401, 401, 429]
        # Changing case is not a way around it
        upper = {**wrong, "email": wrong["email"].upper()}
        response = await client.post(LOGIN, json=upper)
        assert response.status_code == 429
        assert response.headers["X-RateLimit-Limit"] == "2"
        assert int(response.headers["Retry-After"]) >= 1
        # Colleague behind the same NAT address is unaffected
        assert await _statuses(client, 1, "POST", LOGIN, json=b["credentials"]) == [200]

    async def test_successful_logins_do_not_count_as_failures(self, client, limits):
        limits(LOGIN_ACCOUNT_IP="2/60")
        user = await _new_user(client)
        assert await _statuses(client, 5, "POST", LOGIN, json=user["credentials"]) == [200] * 5

    async def test_login_ip_limit_covers_many_accounts(self, client, limits):
        limits(LOGIN_IP="3/60")
        statuses = [
            (await client.post(LOGIN, json={"email": f"x{i}@e.com", "password": "p"})).status_code
            for i in range(4)
        ]
        assert statuses == [401, 401, 401, 429]

    @pytest.mark.parametrize("name", ["register", "refresh"])
    async def test_register_and_refresh_limits(self, client, limits, name):
        limits(**{f"{name.upper()}_IP": "2/60"})
        url = f"/api/v1/auth/{name}"
        assert await _statuses(client, 3, "POST", url, json={}) == [422, 422, 429]


class TestRedisUnavailable:
    async def test_general_traffic_is_allowed_and_logged(self, client, redis_down):
        with capture_logs() as logs:
            response = await client.get(URLS)
        assert response.status_code == 401
        entry = next(e for e in logs if e["event"] == "Rate limiter unavailable")
        assert entry["action"] == "allow"
        assert "s3cret" not in str(logs)

    async def test_login_fails_closed(self, client, redis_down):
        response = await client.post(LOGIN, json={"email": "a@e.com", "password": "p"})
        assert response.status_code == 503
        assert response.headers["Retry-After"] == "5"

    async def test_fail_closed_is_configurable(self, client, redis_down, limits):
        limits(FAIL_CLOSED="")
        response = await client.post(LOGIN, json={"email": "a@e.com", "password": "p"})
        assert response.status_code == 401


async def test_route_exception_does_not_run_request_twice(limiter_redis):
    """Regression: the old middleware retried the route on any exception."""
    app = create_app()
    calls = 0

    async def _broken_db():
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")
        yield

    app.dependency_overrides[get_db] = _broken_db
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/some-slug")
    assert response.status_code == 500
    assert calls == 1
