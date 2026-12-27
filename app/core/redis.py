
"""
Redis client management.

WHY REDIS?
- In-memory data access with low latency.
- Atomic operations (INCR, EXPIRE, SETNX).
- Supports rate limiting and caching.
- Sorted Sets support leaderboards and analytics.

CACHE-ASIDE PATTERN:
1. Request arrives → check Redis.
2. Cache hit → return cached value.
3. Cache miss → query PostgreSQL → populate Redis.
4. On update/delete → invalidate cache.

REDIS ARCHITECTURE:
- Redis Cluster: distributes keys across 16384 hash slots.
- Redis Sentinel: provides high availability and failover.
"""

import logging

from collections.abc import AsyncGenerator
from typing import Any

import redis.asyncio as aioredis

from app.core.config import settings


# ─────────────────────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────────────────────

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
# CACHE TTL CONSTANTS (SECONDS)
# ─────────────────────────────────────────────────────────────

URL_CACHE_TTL = 3600          # 1 hour
USER_CACHE_TTL = 300           # 5 minutes
ANALYTICS_CACHE_TTL = 60       # 1 minute

RATE_LIMIT_TTL = settings.RATE_LIMIT_WINDOW_SECONDS


# ─────────────────────────────────────────────────────────────
# REDIS KEY NAMESPACE HELPERS
# ─────────────────────────────────────────────────────────────

def url_cache_key(slug: str) -> str:
    return f"url:slug:{slug}"


def user_cache_key(user_id: str) -> str:
    return f"user:id:{user_id}"


def rate_limit_key(identifier: str) -> str:
    return f"ratelimit:{identifier}"


def token_blocklist_key(jti: str) -> str:
    return f"auth:blocklist:{jti}"


def analytics_key(slug: str, date: str) -> str:
    return f"analytics:{slug}:{date}"


def hot_urls_key() -> str:
    return "urls:hot"


# ─────────────────────────────────────────────────────────────
# REDIS CONNECTION POOL
# ─────────────────────────────────────────────────────────────

_redis_pool: aioredis.Redis | None = None


async def get_redis_pool() -> aioredis.Redis:
    """
    Return a shared Redis client backed by a connection pool.

    WHY CONNECTION POOL?

    Establishing a Redis connection for every request
    introduces unnecessary connection overhead.

    A connection pool reuses connections and limits
    the number of simultaneous connections.
    """

    global _redis_pool

    if _redis_pool is None:

        _redis_pool = aioredis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            max_connections=50,
            socket_connect_timeout=5,
            socket_timeout=5,
            retry_on_timeout=True,
        )

    return _redis_pool


async def close_redis_pool() -> None:
    """
    Gracefully close the Redis connection pool
    during application shutdown.
    """

    global _redis_pool

    if _redis_pool is not None:

        await _redis_pool.aclose()

        _redis_pool = None

        logger.info("Redis connection pool closed")


# ─────────────────────────────────────────────────────────────
# FASTAPI REDIS DEPENDENCY
# ─────────────────────────────────────────────────────────────

async def get_redis() -> AsyncGenerator[aioredis.Redis, None]:
    """
    FastAPI dependency for injecting the shared Redis client.

    Example:

        async def endpoint(
            redis = Depends(get_redis)
        ):
            ...
    """

    pool = await get_redis_pool()

    yield pool


# ─────────────────────────────────────────────────────────────
# REDIS CACHE ABSTRACTION
# ─────────────────────────────────────────────────────────────

class RedisCache:
    """
    High-level abstraction over Redis operations.

    Responsibilities:
    - Get cached values.
    - Set values with expiration.
    - Delete cached values.
    - Check key existence.
    - Increment counters atomically.
    - Manage Sorted Sets.

    Redis is treated as an optional cache for URL lookups.

    Cache failures should not normally prevent
    the application from accessing PostgreSQL.
    """

    def __init__(self, redis: aioredis.Redis) -> None:

        self._r = redis

    # ─────────────────────────────────────────────────────────
    # GET
    # ─────────────────────────────────────────────────────────

    async def get(self, key: str) -> str | None:
        """
        Retrieve a value from Redis.

        Returns:
            str  → Cache hit.
            None → Cache miss or Redis failure.
        """

        try:

            return await self._r.get(key)

        except Exception:

            logger.exception(
                "Redis GET failed for key: %s",
                key,
            )

            # Fail open: caller can query PostgreSQL.
            return None

    # ─────────────────────────────────────────────────────────
    # SET WITH TTL
    # ─────────────────────────────────────────────────────────

    async def set(
        self,
        key: str,
        value: str,
        ttl: int,
    ) -> None:
        """
        Store a value with an expiration time.

        Uses SETEX, which stores the value and TTL
        as a single Redis command.
        """

        if ttl <= 0:
            return

        try:

            await self._r.setex(
                key,
                ttl,
                value,
            )

        except Exception:

            logger.exception(
                "Redis SET failed for key: %s",
                key,
            )

            # Cache failure should not break URL creation.

    # ─────────────────────────────────────────────────────────
    # DELETE
    # ─────────────────────────────────────────────────────────

    async def delete(self, key: str) -> None:
        """
        Delete a cached key.

        Used after URL updates and soft deletion.
        """

        try:

            await self._r.delete(key)

        except Exception:

            logger.exception(
                "Redis DELETE failed for key: %s",
                key,
            )

    # ─────────────────────────────────────────────────────────
    # EXISTS
    # ─────────────────────────────────────────────────────────

    async def exists(self, key: str) -> bool:
        """
        Check whether a Redis key exists.
        """

        try:

            return bool(
                await self._r.exists(key)
            )

        except Exception:

            logger.exception(
                "Redis EXISTS failed for key: %s",
                key,
            )

            return False

    # ─────────────────────────────────────────────────────────
    # ATOMIC INCREMENT + EXPIRATION
    # ─────────────────────────────────────────────────────────

    async def increment(
        self,
        key: str,
        ttl: int | None = None,
    ) -> int:
        """
        Atomically increment a counter and optionally
        assign expiration on its first increment.

        WHY LUA?

        INCR and EXPIRE as separate commands can leave
        a counter without expiration if the application
        fails between those commands.

        Lua executes both operations atomically.
        """

        script = """
        local count = redis.call('INCR', KEYS[1])

        if count == 1 and tonumber(ARGV[1]) > 0 then
            redis.call('EXPIRE', KEYS[1], ARGV[1])
        end

        return count
        """

        expiration = ttl if ttl is not None else 0

        if expiration < 0:
            raise ValueError("TTL cannot be negative")

        return await self._r.eval(
            script,
            1,
            key,
            expiration,
        )

    # ─────────────────────────────────────────────────────────
    # SORTED SET ADD
    # ─────────────────────────────────────────────────────────

    async def zadd(
        self,
        key: str,
        mapping: dict[str, float],
        ttl: int | None = None,
    ) -> None:
        """
        Add members to a Redis Sorted Set.

        Optionally set key expiration.

        Used for leaderboard and analytics operations.
        """

        async with self._r.pipeline(
            transaction=True
        ) as pipe:

            pipe.zadd(
                key,
                mapping,
            )

            if ttl is not None and ttl > 0:

                pipe.expire(
                    key,
                    ttl,
                )

            await pipe.execute()

    # ─────────────────────────────────────────────────────────
    # SORTED SET INCREMENT
    # ─────────────────────────────────────────────────────────

    async def zincrby(
        self,
        key: str,
        amount: float,
        member: str,
    ) -> None:
        """
        Increment the score of a member in a Sorted Set.

        Useful for tracking URL popularity.
        """

        await self._r.zincrby(
            key,
            amount,
            member,
        )

    # ─────────────────────────────────────────────────────────
    # SORTED SET READ (DESCENDING)
    # ─────────────────────────────────────────────────────────

    async def zrevrange(
        self,
        key: str,
        start: int,
        end: int,
    ) -> list[str]:
        """
        Retrieve Sorted Set members in descending
        order of their scores.
        """

        return await self._r.zrevrange(
            key,
            start,
            end,
        )
