"""
Sliding Window Log rate limiter backed by Redis Sorted Sets.

Each bucket is one sorted set: member = request ID, score = arrival time (ms).

A single Lua script evaluates every bucket that applies to a request (for
example IP + user) and records the request only when ALL of them have room:
- Concurrent requests cannot race between the count and the insert.
- A request rejected by one bucket does not use up quota in another, so a user
  who is over their own limit cannot drain the IP quota shared with colleagues.
- Rejected requests are never stored, so a bucket holds at most `limit` members.

Time comes from Redis (TIME), so replicas with skewed clocks still agree.

NOTE: a multi-key script needs all keys in one hash slot on Redis Cluster. This
project runs a single Redis node; hash tags would be needed before clustering.
"""

import math
from dataclasses import dataclass
from uuid import uuid4

import redis.asyncio as aioredis

from app.core.config import parse_rate
from app.core.redis import get_redis_pool, rate_limit_key

# KEYS     = buckets
# ARGV[1]  = request ID, then (limit, window_ms) per bucket
# Returns  {allowed, remaining_1, reset_ms_1, blocked_1, remaining_2, ...}
_SLIDING_WINDOW_LUA = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000 + math.floor(tonumber(time[2]) / 1000)
local allowed = 1
local counts = {}
local blocked = {}

for i = 1, #KEYS do
    local limit = tonumber(ARGV[2 * i])
    local window = tonumber(ARGV[2 * i + 1])
    redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now - window)
    counts[i] = redis.call('ZCARD', KEYS[i])
    blocked[i] = 0
    if counts[i] >= limit then
        blocked[i] = 1
        allowed = 0
    end
end

local result = {allowed}
for i = 1, #KEYS do
    local limit = tonumber(ARGV[2 * i])
    local window = tonumber(ARGV[2 * i + 1])
    if allowed == 1 then
        redis.call('ZADD', KEYS[i], now, ARGV[1])
        redis.call('PEXPIRE', KEYS[i], window)
        counts[i] = counts[i] + 1
    end
    -- Entry whose expiry frees the next slot. Not simply the oldest one if the
    -- limit was lowered while the bucket was already fuller than that.
    local index = math.max(0, counts[i] - limit)
    local entry = redis.call('ZRANGE', KEYS[i], index, index, 'WITHSCORES')
    local reset = 0
    if entry[2] then
        reset = tonumber(entry[2]) + window - now
    end
    table.insert(result, math.max(0, limit - counts[i]))
    table.insert(result, reset)
    table.insert(result, blocked[i])
end
return result
"""


@dataclass(frozen=True)
class RateLimitRule:
    """One bucket to enforce, e.g. RateLimitRule("login:ip:1.2.3.4", "30/60")."""

    bucket: str
    rate: str  # "<requests>/<window seconds>"

    @property
    def key(self) -> str:
        return rate_limit_key(self.bucket)


@dataclass(frozen=True)
class RateLimitResult:
    """Outcome for the most restrictive bucket of a request."""

    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    request_id: str

    @property
    def headers(self) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(self.remaining),
            "X-RateLimit-Reset": str(self.reset_seconds),
        }
        if not self.allowed:
            headers["Retry-After"] = str(self.reset_seconds)
        return headers


class SlidingWindowRateLimiter:
    def __init__(self, redis: aioredis.Redis) -> None:
        self._r = redis

    async def hit(self, rules: list[RateLimitRule]) -> RateLimitResult:
        """Record a request against every rule, or none if any is exhausted."""
        request_id = uuid4().hex
        limits: list[int] = []
        args: list[str | int] = [request_id]
        for rule in rules:
            limit, window = parse_rate(rule.rate)
            limits.append(limit)
            args += [limit, window * 1000]

        raw = await self._r.eval(
            _SLIDING_WINDOW_LUA, len(rules), *[rule.key for rule in rules], *args
        )

        allowed = bool(raw[0])
        buckets = [
            (limit, *raw[1 + 3 * i : 4 + 3 * i]) for i, limit in enumerate(limits)
        ]
        if allowed:
            limit, remaining, reset_ms, _ = min(buckets, key=lambda b: b[1])
        else:
            # The client must wait for the slowest exhausted bucket.
            limit, remaining, reset_ms, _ = max(
                (b for b in buckets if b[3]), key=lambda b: b[2]
            )

        return RateLimitResult(
            allowed=allowed,
            limit=limit,
            remaining=remaining,
            reset_seconds=max(1, math.ceil(reset_ms / 1000)),
            request_id=request_id,
        )

    async def release(self, rules: list[RateLimitRule], request_id: str) -> None:
        """Give back a recorded request (used so successful logins are free)."""
        async with self._r.pipeline(transaction=True) as pipe:
            for rule in rules:
                pipe.zrem(rule.key, request_id)
            await pipe.execute()


async def get_rate_limiter() -> SlidingWindowRateLimiter:
    return SlidingWindowRateLimiter(await get_redis_pool())
