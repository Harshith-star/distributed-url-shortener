
"""URL Repository — data access layer for URL model."""

import uuid

from datetime import UTC, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.url import URL


class URLRepository:

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    # ─────────────────────────────────────────────────────────
    # CREATE
    # ─────────────────────────────────────────────────────────

    async def create(
        self,
        *,
        slug: str,
        long_url: str,
        url_hash: str,
        owner_id: uuid.UUID,
        title: str | None = None,
        is_custom_alias: bool = False,
        expires_at=None,
    ) -> URL:

        url = URL(
            slug=slug,
            long_url=long_url,
            url_hash=url_hash,
            owner_id=owner_id,
            title=title,
            is_custom_alias=is_custom_alias,
            expires_at=expires_at,
        )

        self._db.add(url)

        # Commit persists the record and enforces DB constraints.
        await self._db.commit()

        # Refresh retrieves database-generated values.
        await self._db.refresh(url)

        return url

    # ─────────────────────────────────────────────────────────
    # READ BY SLUG
    # ─────────────────────────────────────────────────────────

    async def get_by_slug(self, slug: str) -> URL | None:

        result = await self._db.execute(
            select(URL).where(URL.slug == slug)
        )

        return result.scalar_one_or_none()

    # ─────────────────────────────────────────────────────────
    # READ BY ID
    # ─────────────────────────────────────────────────────────

    async def get_by_id(
        self,
        url_id: uuid.UUID,
    ) -> URL | None:

        result = await self._db.execute(
            select(URL).where(URL.id == url_id)
        )

        return result.scalar_one_or_none()

    # ─────────────────────────────────────────────────────────
    # READ BY OWNER + PAGINATION
    # ─────────────────────────────────────────────────────────

    async def get_by_owner(
        self,
        owner_id: uuid.UUID,
        *,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[URL], int]:

        base_query = select(URL).where(
            URL.owner_id == owner_id,
            URL.is_active.is_(True),
        )

        # Count total records.
        count_result = await self._db.execute(
            select(func.count()).select_from(
                base_query.subquery()
            )
        )

        total = count_result.scalar_one()

        # Fetch requested page.
        result = await self._db.execute(
            base_query
            .order_by(URL.created_at.desc())
            .offset((page - 1) * size)
            .limit(size)
        )

        return result.scalars().all(), total

    # ─────────────────────────────────────────────────────────
    # CHECK SLUG UNIQUENESS
    # ─────────────────────────────────────────────────────────

    async def slug_exists(self, slug: str) -> bool:

        result = await self._db.execute(
            select(URL.id).where(
                URL.slug == slug
            )
        )

        return result.scalar_one_or_none() is not None

    # ─────────────────────────────────────────────────────────
    # DUPLICATE URL DETECTION
    # ─────────────────────────────────────────────────────────

    async def hash_exists_for_owner(
        self,
        url_hash: str,
        owner_id: uuid.UUID,
    ) -> URL | None:

        """
        Find an existing active, non-expired URL
        belonging to the same owner.
        """

        now = datetime.now(UTC)

        result = await self._db.execute(
            select(URL).where(
                URL.url_hash == url_hash,
                URL.owner_id == owner_id,
                URL.is_active.is_(True),

                or_(
                    URL.expires_at.is_(None),
                    URL.expires_at > now,
                ),
            )
        )

        return result.scalar_one_or_none()

    # ─────────────────────────────────────────────────────────
    # UPDATE
    # ─────────────────────────────────────────────────────────

    async def update(
        self,
        url: URL,
        **fields: object,
    ) -> URL:

        for field, value in fields.items():
            setattr(url, field, value)

        await self._db.commit()
        await self._db.refresh(url)

        return url

    # ─────────────────────────────────────────────────────────
    # ATOMIC CLICK COUNTER
    # ─────────────────────────────────────────────────────────

    async def increment_click_count(
        self,
        slug: str,
    ) -> None:

        """
        Atomic SQL increment.

        Avoids read-modify-write race conditions
        when multiple users click simultaneously.
        """

        await self._db.execute(
            update(URL)
            .where(URL.slug == slug)
            .values(
                click_count=URL.click_count + 1
            )
        )

        await self._db.commit()

    # ─────────────────────────────────────────────────────────
    # SOFT DELETE
    # ─────────────────────────────────────────────────────────

    async def soft_delete(
        self,
        url: URL,
    ) -> None:

        url.is_active = False

        await self._db.commit()

    # ─────────────────────────────────────────────────────────
    # TOP URLS
    # ─────────────────────────────────────────────────────────

    async def get_top_urls(
        self,
        limit: int = 10,
    ) -> list[URL]:

        result = await self._db.execute(
            select(URL)
            .where(URL.is_active.is_(True))
            .order_by(URL.click_count.desc())
            .limit(limit)
        )

        return result.scalars().all()
