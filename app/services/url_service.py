"""
URL Service — core business logic for URL shortening.

ARCHITECTURE:
1. NanoID for distributed, random slug generation.
2. PostgreSQL for persistent URL storage.
3. Redis for cache-aside URL resolution.
4. BackgroundTasks for asynchronous click analytics.
5. IntegrityError handling for database-level collision protection.
"""

import hashlib
import math
import uuid

from datetime import UTC, datetime, timedelta

from fastapi import BackgroundTasks
from nanoid import generate as nanoid_generate
from sqlalchemy.exc import IntegrityError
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

from app.schemas.url import (
    URLCreate,
    URLListResponse,
    URLResponse,
    URLUpdate,
)


# ─────────────────────────────────────────────────────────────
# NANOID CONFIGURATION
# ─────────────────────────────────────────────────────────────

# URL-safe alphabet containing 64 symbols.
NANOID_ALPHABET = (
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_-"
)


def _generate_slug(length: int) -> str:
    """
    Generate a cryptographically random URL-safe slug.
    """
    return nanoid_generate(
        alphabet=NANOID_ALPHABET,
        size=length,
    )


# ─────────────────────────────────────────────────────────────
# URL UTILITIES
# ─────────────────────────────────────────────────────────────

def _hash_url(url: str) -> str:
    """
    Generate SHA-256 hash of a URL.

    Used for duplicate URL detection.
    Returns a fixed-length 64-character hexadecimal string.
    """
    return hashlib.sha256(
        url.encode("utf-8")
    ).hexdigest()


def _build_short_url(slug: str) -> str:
    """
    Construct the complete shortened URL.
    """
    return f"{settings.BASE_URL}/{slug}"


def _is_expired(expires_at: datetime | None) -> bool:
    """
    Check whether a URL has expired.
    """
    if expires_at is None:
        return False

    return expires_at <= datetime.now(UTC)


# ─────────────────────────────────────────────────────────────
# URL SERVICE
# ─────────────────────────────────────────────────────────────

class URLService:

    def __init__(
        self,
        db: AsyncSession,
        cache: RedisCache,
    ) -> None:

        self._db = db

        self._url_repo = URLRepository(db)
        self._analytics_repo = AnalyticsRepository(db)

        self._cache = cache

    # ─────────────────────────────────────────────────────────
    # CACHE UTILITIES
    # ─────────────────────────────────────────────────────────

    def _get_cache_ttl(
        self,
        expires_at: datetime | None,
    ) -> int:
        """
        Calculate Redis TTL.

        Cache lifetime must never exceed the URL's remaining lifetime.

        Example:

        Configured Redis TTL = 3600 seconds
        URL expires in        = 600 seconds

        Actual Redis TTL      = 600 seconds
        """

        ttl = URL_CACHE_TTL

        if expires_at is not None:

            remaining_seconds = int(
                (expires_at - datetime.now(UTC)).total_seconds()
            )

            if remaining_seconds <= 0:
                raise URLExpiredException(
                    "Cannot cache an expired URL"
                )

            ttl = min(ttl, remaining_seconds)

        return max(1, int(ttl))

    async def _cache_url(
        self,
        slug: str,
        long_url: str,
        expires_at: datetime | None,
    ) -> None:
        """
        Store a URL in Redis with an expiration-aware TTL.
        """

        ttl = self._get_cache_ttl(expires_at)

        await self._cache.set(
            url_cache_key(slug),
            long_url,
            ttl=ttl,
        )

    # ─────────────────────────────────────────────────────────
    # CREATE SHORT URL
    # ─────────────────────────────────────────────────────────

    async def create_short_url(
        self,
        data: URLCreate,
        owner_id: uuid.UUID,
    ) -> URLResponse:

        """
        Create a shortened URL.

        Steps:

        1. Convert URL to string.
        2. Calculate URL hash.
        3. Handle custom alias if provided.
        4. Check duplicate URLs for automatic aliases.
        5. Generate NanoID.
        6. Insert into PostgreSQL.
        7. Handle database collisions.
        8. Populate Redis cache.
        9. Return URL response.
        """

        long_url = str(data.long_url)

        url_hash = _hash_url(long_url)

        # ─────────────────────────────────────────────────────
        # STEP 1: Determine expiration
        # ─────────────────────────────────────────────────────

        expires_at = data.expires_at

        if expires_at is None:

            expires_at = (
                datetime.now(UTC)
                + timedelta(minutes=30)
            )

        if _is_expired(expires_at):
            raise URLExpiredException(
                "Expiration time must be in the future"
            )

        # ─────────────────────────────────────────────────────
        # STEP 2: Prepare common database fields
        # ─────────────────────────────────────────────────────

        create_fields = {
            "long_url": long_url,
            "url_hash": url_hash,
            "owner_id": owner_id,
            "title": data.title,
            "expires_at": expires_at,
        }

        # ─────────────────────────────────────────────────────
        # STEP 3: Custom alias handling
        # ─────────────────────────────────────────────────────

        if data.custom_alias:

            slug = data.custom_alias

            existing = await self._get_reusable_alias(
                slug,
                url_hash,
                owner_id,
            )

            if existing:
                return self._to_response(existing)

            try:

                url = await self._url_repo.create(
                    slug=slug,
                    is_custom_alias=True,
                    **create_fields,
                )

            except IntegrityError:

                # Roll back the failed transaction.
                await self._db.rollback()

                # The alias might have been claimed by
                # another request after our initial check.
                existing = await self._get_reusable_alias(
                    slug,
                    url_hash,
                    owner_id,
                )

                if existing:
                    return self._to_response(existing)

                # An unrelated database constraint failed.
                raise

        # ─────────────────────────────────────────────────────
        # STEP 4: Automatic URL deduplication
        # ─────────────────────────────────────────────────────

        else:

            existing = await self._url_repo.hash_exists_for_owner(
                url_hash,
                owner_id,
            )

            if existing:
                return self._to_response(existing)

            # ─────────────────────────────────────────────────
            # STEP 5: Generate unique NanoID with DB retries
            # ─────────────────────────────────────────────────

            max_retries = 3

            url = None

            for attempt in range(max_retries):

                # Use a longer slug on the final attempt.
                slug_length = settings.NANOID_LENGTH

                if attempt == max_retries - 1:
                    slug_length += 2

                slug = _generate_slug(slug_length)

                # Fast pre-check.
                if await self._url_repo.slug_exists(slug):
                    continue

                try:

                    url = await self._url_repo.create(
                        slug=slug,
                        is_custom_alias=False,
                        **create_fields,
                    )

                    break

                except IntegrityError:

                    # A concurrent request may have inserted
                    # the same slug after our availability check.
                    await self._db.rollback()

                    # Another request may also have created
                    # the same URL for this owner.
                    existing = await self._url_repo.hash_exists_for_owner(
                        url_hash,
                        owner_id,
                    )

                    if existing:
                        return self._to_response(existing)

                    # Otherwise retry with a new NanoID.

            if url is None:

                raise RuntimeError(
                    "Unable to generate a unique URL slug "
                    "after maximum retry attempts"
                )

        # ─────────────────────────────────────────────────────
        # STEP 6: Populate Redis cache
        # ─────────────────────────────────────────────────────

        await self._cache_url(
            slug=url.slug,
            long_url=long_url,
            expires_at=url.expires_at,
        )

        return self._to_response(url)

    # ─────────────────────────────────────────────────────────
    # REDIRECT
    # ─────────────────────────────────────────────────────────

    async def redirect(
        self,
        slug: str,
        background_tasks: BackgroundTasks,
        request_meta: dict,
    ) -> str:

        """
        Resolve a shortened URL.

        Cache-aside strategy:

        1. Check Redis.
        2. Cache hit → return long URL.
        3. Cache miss → query PostgreSQL.
        4. Validate active status and expiration.
        5. Populate Redis.
        6. Schedule click analytics in background.
        """

        # ─────────────────────────────────────────────────────
        # STEP 1: Check Redis
        # ─────────────────────────────────────────────────────

        cached_url = await self._cache.get(
            url_cache_key(slug)
        )

        if cached_url is not None:

            # Cache TTL was bounded by URL expiration.
            # Schedule analytics without blocking redirect.
            background_tasks.add_task(
                self._record_click_background,
                slug=slug,
                request_meta=request_meta,
            )

            return cached_url

        # ─────────────────────────────────────────────────────
        # STEP 2: Cache miss → PostgreSQL
        # ─────────────────────────────────────────────────────

        url = await self._url_repo.get_by_slug(slug)

        if not url or not url.is_active:

            raise URLNotFoundException(
                f"Slug '{slug}' not found"
            )

        # ─────────────────────────────────────────────────────
        # STEP 3: Check expiration
        # ─────────────────────────────────────────────────────

        if _is_expired(url.expires_at):

            raise URLExpiredException(
                f"URL '{slug}' has expired"
            )

        # ─────────────────────────────────────────────────────
        # STEP 4: Populate Redis
        # ─────────────────────────────────────────────────────

        await self._cache_url(
            slug=url.slug,
            long_url=url.long_url,
            expires_at=url.expires_at,
        )

        # ─────────────────────────────────────────────────────
        # STEP 5: Schedule analytics
        # ─────────────────────────────────────────────────────

        background_tasks.add_task(
            self._record_click_background,
            slug=slug,
            request_meta=request_meta,
        )

        return url.long_url

    # ─────────────────────────────────────────────────────────
    # BACKGROUND CLICK ANALYTICS
    # ─────────────────────────────────────────────────────────

    async def _record_click_background(
        self,
        slug: str,
        request_meta: dict,
    ) -> None:

        """
        Record click analytics after redirect response.

        Records:
        - Click count
        - Visitor hash
        - IP address
        - Country
        - City
        - Browser
        - Operating system
        - Device type
        - Referrer
        - User agent

        BackgroundTasks is suitable for lightweight tasks.

        For durable, retryable, distributed analytics,
        consider Celery or a message broker.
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

    # ─────────────────────────────────────────────────────────
    # GET SINGLE URL
    # ─────────────────────────────────────────────────────────

    async def get_url(
        self,
        slug: str,
        owner_id: uuid.UUID,
    ) -> URLResponse:

        url = await self._get_owned_url(
            slug,
            owner_id,
        )

        return self._to_response(url)

    # ─────────────────────────────────────────────────────────
    # LIST USER URLS
    # ─────────────────────────────────────────────────────────

    async def list_urls(
        self,
        owner_id: uuid.UUID,
        page: int = 1,
        size: int = 20,
    ) -> URLListResponse:

        items, total = await self._url_repo.get_by_owner(
            owner_id,
            page=page,
            size=size,
        )

        return URLListResponse(
            items=[
                self._to_response(url)
                for url in items
            ],
            total=total,
            page=page,
            size=size,
            pages=math.ceil(total / size) if total else 0,
        )

    # ─────────────────────────────────────────────────────────
    # UPDATE URL
    # ─────────────────────────────────────────────────────────

    async def update_url(
        self,
        slug: str,
        data: URLUpdate,
        owner_id: uuid.UUID,
    ) -> URLResponse:

        """
        Update an existing shortened URL.

        1. Verify ownership.
        2. Extract only provided fields.
        3. Keep the current expiry unless one was provided;
           an explicit null removes it.
        4. Recalculate URL hash when long URL changes.
        5. Update PostgreSQL.
        6. Invalidate Redis cache.
        """

        url = await self._get_owned_url(
            slug,
            owner_id,
        )

        update_fields = data.model_dump(
            exclude_unset=True
        )

        # Recalculate hash when destination URL changes.
        if "long_url" in update_fields:

            update_fields["long_url"] = str(
                update_fields["long_url"]
            )

            update_fields["url_hash"] = _hash_url(
                update_fields["long_url"]
            )

        # Prevent updating a URL to an already-past expiry.
        if (
            "expires_at" in update_fields
            and _is_expired(update_fields["expires_at"])
        ):

            raise URLExpiredException(
                "Expiration time must be in the future"
            )

        updated = await self._url_repo.update(
            url,
            **update_fields,
        )

        # Invalidate cache to prevent stale URL resolution.
        await self._cache.delete(
            url_cache_key(slug)
        )

        return self._to_response(updated)

    # ─────────────────────────────────────────────────────────
    # DELETE URL
    # ─────────────────────────────────────────────────────────

    async def delete_url(
        self,
        slug: str,
        owner_id: uuid.UUID,
    ) -> None:

        url = await self._get_owned_url(
            slug,
            owner_id,
        )

        await self._url_repo.soft_delete(url)

        # Remove cached destination.
        await self._cache.delete(
            url_cache_key(slug)
        )

    # ─────────────────────────────────────────────────────────
    # CUSTOM ALIAS LOOKUP
    # ─────────────────────────────────────────────────────────

    async def _get_reusable_alias(
        self,
        slug: str,
        url_hash: str,
        owner_id: uuid.UUID,
    ):
        """
        Return the owner's working link if it already maps this
        alias to the same destination, or None if the alias is free.

        Anything else is a conflict, including the owner's own
        deleted or expired link: returning it would hand back
        a short URL that does not redirect.
        """

        url = await self._url_repo.get_by_slug(slug)

        if url is None:
            return None

        if (
            url.owner_id == owner_id
            and url.url_hash == url_hash
            and url.is_active
            and not _is_expired(url.expires_at)
        ):
            return url

        raise AliasAlreadyExistsException(
            f"Alias '{slug}' is already taken"
        )

    # ─────────────────────────────────────────────────────────
    # OWNERSHIP VALIDATION
    # ─────────────────────────────────────────────────────────

    async def _get_owned_url(
        self,
        slug: str,
        owner_id: uuid.UUID,
    ):

        url = await self._url_repo.get_by_slug(slug)

        if not url:

            raise URLNotFoundException(
                f"URL '{slug}' not found"
            )

        if url.owner_id != owner_id:

            raise URLOwnershipException(
                "You don't own this URL"
            )

        return url

    # ─────────────────────────────────────────────────────────
    # RESPONSE MAPPING
    # ─────────────────────────────────────────────────────────

    def _to_response(self, url) -> URLResponse:

        response = URLResponse.model_validate(url)

        response.short_url = _build_short_url(
            url.slug
        )

        return response