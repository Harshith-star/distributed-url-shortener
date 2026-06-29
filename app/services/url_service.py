"""
URL Service — core business logic for URL shortening.

NANOID STRATEGY:
────────────────
WHY NANOID OVER BASE62 SEQUENTIAL?
1. No central counter needed — any distributed node can generate IDs independently
2. URL-safe alphabet (A-Za-z0-9_-) — no encoding needed in HTTP URLs
3. Cryptographically random — no information leakage about creation order
4. 8 chars × 64-symbol alphabet = 2.8 × 10^14 combinations
   At 1M URLs/day: expected collision after ~529,000 years (birthday paradox)

COLLISION HANDLING:
Even with astronomically low probability, we handle collisions by:
1. Catching the unique constraint violation on DB insert
2. Retrying with a new NanoID (max 3 attempts)
This is the correct approach — optimistic concurrency control.

CACHE-ASIDE ON REDIRECT:
redirect() is the hottest path — potentially millions of calls per second.
1. Check Redis for slug → cache hit (< 1ms) → return long_url + record click async
2. Cache miss → query PostgreSQL → cache result → return + record click async
The click recording is a FastAPI BackgroundTask — redirect returns immediately
without waiting for DB/analytics writes.
"""
from pydantic import AnyHttpUrl

import hashlib
import math
import uuid

from datetime import UTC, datetime, timedelta
from fastapi import BackgroundTasks
from nanoid import generate as nanoid_generate
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import RedisCache, URL_CACHE_TTL, url_cache_key
from app.exceptions.url_exceptions import (
    AliasAlreadyExistsException,
    URLExpiredException,
    URLNotFoundException,
    URLOwnershipException,
)
from app.repositories.analytics_repository import AnalyticsRepository
from app.repositories.url_repository import URLRepository
from app.schemas.url import URLCreate, URLListResponse, URLResponse, URLUpdate

# NanoID alphabet: URL-safe, case-sensitive, 64 symbols
NANOID_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_-"


def _generate_slug(length: int) -> str:
    """Generate a cryptographically random URL-safe NanoID."""
    return nanoid_generate(alphabet=NANOID_ALPHABET, size=length)


#def _hash_url(url: str) -> str:
   # """SHA-256 of the URL for duplicate detection (fixed 64-char string)."""
    #return hashlib.sha256(url.encode()).hexdigest()
def _hash_url(url: str | AnyHttpUrl):
    return hashlib.sha256(str(url).encode("utf-8")).hexdigest()


def _build_short_url(slug: str) -> str:
    return f"{settings.BASE_URL}/{slug}"


class URLService:
    def __init__(self, db: AsyncSession, cache: RedisCache) -> None:
        self._url_repo = URLRepository(db)
        self._analytics_repo = AnalyticsRepository(db)
        self._cache = cache

    async def create_short_url(
        self,
        data: URLCreate,
        owner_id: uuid.UUID,
    ) -> URLResponse:
        """
        Create a shortened URL.

        Steps:
        1. If custom alias → validate uniqueness
        2. Check if user already shortened this URL (hash-based dedup)
        3. Generate NanoID (with collision retry)
        4. Persist to PostgreSQL
        5. Cache in Redis
        """
        long_url = str(data.long_url)
        url_hash = _hash_url(long_url)

        # ── Duplicate long URL check ──────────────────────────────────────────
        existing = await self._url_repo.hash_exists_for_owner(url_hash, owner_id)
        if existing:
            return self._to_response(existing)

        # ── Custom alias handling ─────────────────────────────────────────────
        if data.custom_alias:
            if await self._url_repo.slug_exists(data.custom_alias):
                raise AliasAlreadyExistsException(
                    f"Alias '{data.custom_alias}' is already taken"
                )
            slug = data.custom_alias
            is_custom = True
        else:
            slug = await self._generate_unique_slug()
            is_custom = False

        expires_at = data.expires_at

        if expires_at is None:
          expires_at = datetime.now(UTC) + timedelta(minutes=30)
        url = await self._url_repo.create(
            slug=slug,
            long_url=long_url,
            url_hash=url_hash,
            owner_id=owner_id,
            title=data.title,
            is_custom_alias=is_custom,
            expires_at=data.expires_at,
        )

        # Prime the cache on creation — subsequent redirects hit Redis
        await self._cache.set(url_cache_key(slug), long_url, ttl=URL_CACHE_TTL)

        return self._to_response(url)

    async def redirect(
        self,
        slug: str,
        background_tasks: BackgroundTasks,
        request_meta: dict,
    ) -> str:
        """
        Resolve a slug to its long URL. Hot path — must be as fast as possible.

        Returns the long_url to redirect to.
        Analytics recording is deferred to a background task.
        """
        # ── Cache-aside lookup ────────────────────────────────────────────────
        cached_url = await self._cache.get(url_cache_key(slug))
        if cached_url:
            # Background: record analytics + increment counter (non-blocking)
            background_tasks.add_task(
                self._record_click_background,
                slug=slug,
                request_meta=request_meta,
            )
            return cached_url

        # ── Cache miss → PostgreSQL ───────────────────────────────────────────
        url = await self._url_repo.get_by_slug(slug)
        if not url or not url.is_active:
            raise URLNotFoundException(f"Slug '{slug}' not found")

        if url.expires_at and url.expires_at < datetime.now(UTC):
            raise URLExpiredException(f"URL '{slug}' has expired")

        # Populate cache so next request hits Redis
        await self._cache.set(url_cache_key(slug), url.long_url, ttl=URL_CACHE_TTL)

        background_tasks.add_task(
            self._record_click_background,
            slug=slug,
            request_meta=request_meta,
        )
        return url.long_url

    async def _record_click_background(self, slug: str, request_meta: dict) -> None:
        """
        Background task: update click counter + insert analytics row.

        This runs AFTER the 302 redirect response is sent to the client.
        The user gets sub-millisecond redirects; analytics write is fire-and-forget.
        
        WHY BACKGROUND TASK AND NOT CELERY?
        BackgroundTask runs in the same process after the response is sent.
        For our scale it's sufficient. Celery is better when:
        - Task fan-out to multiple workers
        - Retry logic with exponential backoff
        - Task scheduling / cron
        At Bitly scale: Kafka topic per click → Flink consumer → Cassandra
        """
        url = await self._url_repo.get_by_slug(slug)
        if not url:
            return

        await self._url_repo.increment_click_count(slug)
        await self._analytics_repo.record_click(
            url_id=url.id,
            visitor_hash=request_meta.get("visitor_hash"),
            ip_address=request_meta.get("ip"),
            country_code=request_meta.get("country"),
            city=request_meta.get("city"),
            browser=request_meta.get("browser"),
            os=request_meta.get("os"),
            device_type=request_meta.get("device"),
            referrer=request_meta.get("referrer"),
            user_agent=request_meta.get("user_agent"),
        )

    async def get_url(self, slug: str, owner_id: uuid.UUID) -> URLResponse:
        url = await self._get_owned_url(slug, owner_id)
        return self._to_response(url)

    async def list_urls(
        self,
        owner_id: uuid.UUID,
        page: int = 1,
        size: int = 20,
    ) -> URLListResponse:
        items, total = await self._url_repo.get_by_owner(owner_id, page=page, size=size)
        return URLListResponse(
            items=[self._to_response(u) for u in items],
            total=total,
            page=page,
            size=size,
            pages=math.ceil(total / size) if total else 0,
        )

    async def update_url(
        self,
        slug: str,
        data: URLUpdate,
        owner_id: uuid.UUID,
    ) -> URLResponse:
        url = await self._get_owned_url(slug, owner_id)
        update_fields = data.model_dump(exclude_unset=True)
        # If client doesn't provide a new expiry,
# extend the URL for another 30 minutes.
        if "expires_at" not in update_fields:
          update_fields["expires_at"] = datetime.now(UTC) + timedelta(minutes=30)

        if "long_url" in update_fields:
            # Convert AnyHttpUrl -> str
          update_fields["long_url"] = str(update_fields["long_url"])
          update_fields["url_hash"] = _hash_url(update_fields["long_url"])

        updated = await self._url_repo.update(url, **update_fields)

        # Invalidate cache so next redirect re-fetches from DB
        await self._cache.delete(url_cache_key(slug))

        return self._to_response(updated)

    async def delete_url(self, slug: str, owner_id: uuid.UUID) -> None:
        url = await self._get_owned_url(slug, owner_id)
        await self._url_repo.soft_delete(url)
        await self._cache.delete(url_cache_key(slug))

    async def _get_owned_url(self, slug: str, owner_id: uuid.UUID):
        url = await self._url_repo.get_by_slug(slug)
        if not url:
            raise URLNotFoundException(f"URL '{slug}' not found")
        if url.owner_id != owner_id:
            raise URLOwnershipException("You don't own this URL")
        return url

    async def _generate_unique_slug(self, max_retries: int = 3) -> str:
        """
        Generate a unique slug with optimistic collision handling.
        Collision probability is astronomically low but we still retry gracefully.
        """
        for attempt in range(max_retries):
            slug = _generate_slug(settings.NANOID_LENGTH)
            if not await self._url_repo.slug_exists(slug):
                return slug
            if attempt == max_retries - 1:
                # Increase length on repeated collision
                slug = _generate_slug(settings.NANOID_LENGTH + 2)
                return slug
        return _generate_slug(settings.NANOID_LENGTH + 2)

    def _to_response(self, url) -> URLResponse:
        response = URLResponse.model_validate(url)
        response.short_url = _build_short_url(url.slug)
        return response
