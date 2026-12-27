
"""
URL ORM model.

NANOID:
- 64-character alphabet, 8 characters.
- 64^8 = 281,474,976,710,656 possible slugs.
- Birthday collision probability reaches approximately 50%
  after 19.75 million generated IDs.
- Database uniqueness constraints and retry logic are essential.

DUPLICATE URL DETECTION:
- url_hash stores SHA-256 of the normalized URL string.
- (owner_id, url_hash) supports per-user duplicate lookup.

EXPIRATION:
- expires_at = NULL means no expiration.
- Expiration is enforced by application logic during redirects.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class URL(Base):
    __tablename__ = "urls"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    # unique=True creates the uniqueness guarantee and its supporting index.
    slug: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        nullable=False,
        comment="NanoID or user-supplied custom alias",
    )

    long_url: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    url_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="SHA-256 hash of the long URL",
    )

    title: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    is_custom_alias: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
        comment="True if the user supplied a custom slug",
    )

    click_count: Mapped[int] = mapped_column(
        BigInteger,
        default=0,
        server_default=text("0"),
        nullable=False,
        comment="Denormalized click counter",
    )

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Explicitly load relationships in queries to avoid accidental
    # implicit database I/O in asynchronous code.
    owner: Mapped["User"] = relationship(
        "User",
        back_populates="urls",
        lazy="raise",
    )

    analytics: Mapped[list["URLAnalytics"]] = relationship(
        "URLAnalytics",
        back_populates="url",
        lazy="raise",
    )

    __table_args__ = (
        Index(
            "ix_urls_owner_active",
            "owner_id",
            "is_active",
        ),
        Index(
            "ix_urls_owner_hash",
            "owner_id",
            "url_hash",
        ),
    )

    def __repr__(self) -> str:
        return f"<URL slug={self.slug!r} active={self.is_active}>"
