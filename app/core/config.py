"""
Application configuration using Pydantic Settings.

WHY PYDANTIC SETTINGS?
- Type-safe environment variable parsing (no silent failures from wrong types)
- Automatic validation at startup — catches config errors before serving traffic
- Supports .env files in development, real env vars in production/Docker
- Single source of truth for all app-wide constants

INTERVIEW TALKING POINT:
In a distributed system, config must be injected — never hardcoded. This lets
us run the same Docker image in dev, staging, and prod by changing env vars only.
"""

from functools import lru_cache
from ipaddress import ip_network
from typing import Any

from pydantic import AnyHttpUrl, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


@lru_cache
def parse_rate(rate: str) -> tuple[int, int]:
    """Parse "<requests>/<window seconds>", e.g. "30/60" → (30, 60)."""
    try:
        limit, window = (int(part) for part in rate.split("/"))
    except ValueError:
        raise ValueError(f"Invalid rate {rate!r}, expected '<requests>/<seconds>'") from None
    if limit < 1 or window < 1:
        raise ValueError(f"Invalid rate {rate!r}, both numbers must be at least 1")
    return limit, window


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",  # Silently ignore unknown env vars
    )

    # ── PostgreSQL ────────────────────────────────────────────────────────────
    DATABASE_HOSTNAME: str = "localhost"
    DATABASE_PORT: int = 5432
    DATABASE_USERNAME: str = "postgres"
    DATABASE_PASSWORD: str = "postgres"
    DATABASE_NAME: str = "urlshortener"

    @property
    def DATABASE_URL(self) -> str:
        """
        Build async DSN dynamically.
        asyncpg is the fastest async PostgreSQL driver — zero-copy binary protocol.
        WHY NOT psycopg3? asyncpg has better FastAPI ecosystem support currently.
        """
        return (
            f"postgresql+asyncpg://{self.DATABASE_USERNAME}:{self.DATABASE_PASSWORD}"
            f"@{self.DATABASE_HOSTNAME}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"
        )

    @property
    def SYNC_DATABASE_URL(self) -> str:
        """Synchronous URL used only by Alembic migrations (not async-aware)."""
        return (
            f"postgresql+psycopg2://{self.DATABASE_USERNAME}:{self.DATABASE_PASSWORD}"
            f"@{self.DATABASE_HOSTNAME}:{self.DATABASE_PORT}/{self.DATABASE_NAME}"
        )

    # ── Redis ─────────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"

    # ── JWT ───────────────────────────────────────────────────────────────────
    SECRET_KEY: str = "change-me-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # ── App ───────────────────────────────────────────────────────────────────
    BASE_URL: str = "http://localhost:8000"
    ENVIRONMENT: str = "development"

    # ── CORS ──────────────────────────────────────────────────────────────────
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:3001"

    @property
    def CORS_ORIGINS_LIST(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]

    # ── Rate Limiting ─────────────────────────────────────────────────────────
    # General limit per IP for anonymous requests without a specific policy
    RATE_LIMIT_REQUESTS: int = Field(100, ge=1)
    RATE_LIMIT_WINDOW_SECONDS: int = Field(60, ge=1)

    # The limits below are "<requests>/<window seconds>"
    RATE_LIMIT_AUTHENTICATED_IP: str = "300/60"  # All signed-in users of one IP
    RATE_LIMIT_USER: str = "100/60"              # All API calls of one user
    RATE_LIMIT_URL_CREATE_USER: str = "30/60"
    RATE_LIMIT_URL_DELETE_USER: str = "30/60"
    RATE_LIMIT_ANALYTICS_USER: str = "60/60"
    RATE_LIMIT_LOGIN_IP: str = "30/60"           # Every attempt
    RATE_LIMIT_LOGIN_ACCOUNT_IP: str = "5/300"   # Failed attempts, account + IP
    RATE_LIMIT_LOGIN_ACCOUNT: str = "30/900"     # Failed attempts, account, any IP
    RATE_LIMIT_REGISTER_IP: str = "10/600"
    RATE_LIMIT_REFRESH_IP: str = "60/60"
    RATE_LIMIT_REDIRECT_IP: str = "300/60"

    # Policies that reject (503) instead of allowing traffic when Redis is down.
    # Names are defined in app/core/rate_limit_policies.py.
    RATE_LIMIT_FAIL_CLOSED: str = "login,register,refresh"

    @field_validator(
        "RATE_LIMIT_AUTHENTICATED_IP",
        "RATE_LIMIT_USER",
        "RATE_LIMIT_URL_CREATE_USER",
        "RATE_LIMIT_URL_DELETE_USER",
        "RATE_LIMIT_ANALYTICS_USER",
        "RATE_LIMIT_LOGIN_IP",
        "RATE_LIMIT_LOGIN_ACCOUNT_IP",
        "RATE_LIMIT_LOGIN_ACCOUNT",
        "RATE_LIMIT_REGISTER_IP",
        "RATE_LIMIT_REFRESH_IP",
        "RATE_LIMIT_REDIRECT_IP",
    )
    @classmethod
    def validate_rate(cls, value: str) -> str:
        parse_rate(value)
        return value

    @property
    def RATE_LIMIT_FAIL_CLOSED_LIST(self) -> list[str]:
        return [name.strip() for name in self.RATE_LIMIT_FAIL_CLOSED.split(",")]

    # ── Reverse Proxies ───────────────────────────────────────────────────────
    # IPs/CIDRs whose X-Forwarded-For header is believed. Empty = trust nobody.
    TRUSTED_PROXIES: str = ""

    @field_validator("TRUSTED_PROXIES")
    @classmethod
    def validate_trusted_proxies(cls, value: str) -> str:
        for entry in filter(None, (part.strip() for part in value.split(","))):
            ip_network(entry, strict=False)
        return value

    @property
    def TRUSTED_PROXIES_LIST(self) -> list[str]:
        return [part.strip() for part in self.TRUSTED_PROXIES.split(",") if part.strip()]

    # ── URL Config ────────────────────────────────────────────────────────────
    NANOID_LENGTH: int = 8
    DEFAULT_URL_EXPIRY_DAYS: int = 365

    # ── Connection Pool ───────────────────────────────────────────────────────
    # WHY POOL? Opening a new DB connection costs ~50-100ms.
    # A pool keeps N connections warm and reuses them.
    # With 10M users, this is the difference between 50ms and 1ms response times.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800  # Recycle connections every 30 min to avoid stale conns

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT == "production"


@lru_cache
def get_settings() -> Settings:
    """
    Cached settings singleton.

    WHY lru_cache?
    - Settings parsing happens once at startup, not on every request.
    - In tests, we can clear the cache and inject test settings.
    - This is the standard FastAPI pattern for app-wide config.
    """
    return Settings()


# Module-level convenience alias
settings = get_settings()
