# 🔗 Distributed URL Shortener

> Production-grade URL shortener built with FastAPI, PostgreSQL, Redis, and NanoID.
> Designed to be interview-ready for Google/Stripe/Bitly-level SWE/SDE roles.

[![FastAPI](https://img.shields.io/badge/FastAPI-0.138-green)](https://fastapi.tiangolo.com)
[![Python](https://img.shields.io/badge/Python-3.12-blue)](https://python.org)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-blue)](https://postgresql.org)
[![Redis](https://img.shields.io/badge/Redis-7-red)](https://redis.io)

---

## Table of Contents

1. [Project Overview](#project-overview)
2. [Architecture](#architecture)
3. [Tech Stack](#tech-stack)
4. [Project Structure](#project-structure)
5. [Quick Start](#quick-start)
6. [Environment Variables](#environment-variables)
7. [Alembic Migrations](#alembic-migrations)
8. [API Documentation](#api-documentation)
9. [Features Deep Dive](#features-deep-dive)
10. [Scalability Design](#scalability-design)
11. [Interview Talking Points](#interview-talking-points)
12. [Future Improvements](#future-improvements)

---

## Project Overview

A production-ready URL shortener that handles:
- **Shortening**: Auto-generated NanoIDs or custom aliases
- **Redirecting**: Sub-millisecond redirects via Redis caching
- **Analytics**: Click tracking by country, browser, OS, device
- **Auth**: JWT (access + refresh tokens) with Redis blocklist revocation
- **Rate Limiting**: Per-IP sliding window via Redis
- **Horizontal Scaling**: Stateless API, connection-pooled DB, shared Redis

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    Client / Browser                      │
└─────────────────────┬───────────────────────────────────┘
                      │ HTTP
┌─────────────────────▼───────────────────────────────────┐
│              Load Balancer (nginx / ALB)                 │
│         - SSL termination                                │
│         - Rate limiting (per-IP headers)                 │
│         - Health check routing                           │
└──────┬──────────────┬──────────────┬────────────────────┘
       │              │              │
┌──────▼───┐   ┌──────▼───┐   ┌──────▼───┐
│ FastAPI  │   │ FastAPI  │   │ FastAPI  │   (N replicas)
│ API #1   │   │ API #2   │   │ API #3   │
│          │   │          │   │          │
│ - Async  │   │ - Async  │   │ - Async  │
│ - JWT    │   │ - JWT    │   │ - JWT    │
│ - NanoID │   │ - NanoID │   │ - NanoID │
└────┬─────┘   └────┬─────┘   └────┬─────┘
     │              │              │
     └──────────────┼──────────────┘
                    │
        ┌───────────┴───────────┐
        │                       │
┌───────▼──────┐      ┌────────▼──────┐
│    Redis 7   │      │  PostgreSQL 16 │
│              │      │               │
│ - URL cache  │      │ - users       │
│ - Rate limit │      │ - urls        │
│ - JWT blocklist│    │ - url_analytics│
│ - Hot URLs   │      │               │
│              │      │ Read Replicas │
└──────────────┘      └───────────────┘
```

### Request Flow (Redirect — Hot Path)

```
GET /{slug}
    │
    ▼
RateLimitMiddleware ──(over limit)──► 429
    │
    ▼
RequestIDMiddleware (attach UUID)
    │
    ▼
RedirectHandler
    │
    ├─ Redis GET url:slug:{slug}
    │       │
    │   hit ├──────────────────────────────────► 302 + BackgroundTask(analytics)
    │       │
    │  miss └──► PostgreSQL SELECT WHERE slug=?
    │               │
    │           not found ──────────────────────► 404
    │               │
    │            expired ──────────────────────► 410
    │               │
    │              found
    │               │
    │           Redis SET url:slug:{slug} (TTL 1h)
    │               │
    │               └──────────────────────────► 302 + BackgroundTask(analytics)
    │
    ▼ (BackgroundTask — after response sent)
    PostgreSQL UPDATE urls SET click_count += 1
    PostgreSQL INSERT INTO url_analytics (...)
```

---

## Tech Stack

| Layer | Technology | Why |
|-------|-----------|-----|
| Web Framework | FastAPI 0.138 | Async, fast, automatic OpenAPI |
| ORM | SQLAlchemy 2.0 (Async) | Type-safe, powerful, production standard |
| DB Driver | asyncpg | Fastest async PostgreSQL driver |
| Database | PostgreSQL 16 | ACID, indexes, JSON, production-proven |
| Migrations | Alembic 1.18 | Schema version control |
| Cache | Redis 7 | Sub-ms latency, atomic ops, pub/sub |
| Auth | python-jose + passlib | JWT + bcrypt |
| ID Generation | NanoID | URL-safe, random, compact |
| Validation | Pydantic v2 | 10x faster than v1, full type safety |
| Logging | structlog | Structured JSON logs for observability |
| Testing | pytest-asyncio + httpx | Modern async test stack |
| Containers | Docker + Compose | Reproducible environments |

---

## Project Structure

```
url-shortener/
├── app/
│   ├── api/
│   │   └── v1/
│   │       ├── endpoints/
│   │       │   ├── auth.py        # Register, login, refresh, logout, me
│   │       │   ├── urls.py        # CRUD for short URLs
│   │       │   ├── analytics.py   # Click analytics
│   │       │   └── redirect.py    # Hot path: GET /{slug} → 302
│   │       └── router.py          # Aggregates all routers under /api/v1
│   ├── core/
│   │   ├── config.py              # Pydantic Settings (env vars)
│   │   ├── database.py            # Async engine, session factory, get_db()
│   │   ├── redis.py               # Redis pool, cache helpers, TTL constants
│   │   ├── security.py            # JWT + bcrypt utilities
│   │   └── logging.py             # structlog configuration
│   ├── models/                    # SQLAlchemy ORM models
│   │   ├── user.py
│   │   ├── url.py
│   │   └── analytics.py
│   ├── schemas/                   # Pydantic request/response schemas
│   │   ├── user.py
│   │   ├── auth.py
│   │   ├── url.py
│   │   ├── analytics.py
│   │   └── common.py
│   ├── repositories/              # Data access layer (SQL queries live here)
│   │   ├── user_repository.py
│   │   ├── url_repository.py
│   │   └── analytics_repository.py
│   ├── services/                  # Business logic (orchestrates repos + cache)
│   │   ├── auth_service.py
│   │   ├── url_service.py
│   │   └── analytics_service.py
│   ├── dependencies/
│   │   └── auth.py                # get_current_user, require_role()
│   ├── middleware/
│   │   ├── request_id.py          # Attach UUID to every request
│   │   └── rate_limit.py          # Redis-based per-IP rate limiting
│   ├── exceptions/
│   │   ├── auth_exceptions.py
│   │   ├── url_exceptions.py
│   │   └── handlers.py            # Global exception → HTTP response mapping
│   ├── utils/
│   │   └── request_parser.py      # Extract IP, UA, country from request
│   └── main.py                    # App factory, lifespan, middleware registration
├── alembic/
│   ├── versions/
│   │   └── 20260101_000000_initial_schema.py
│   ├── env.py                     # Alembic environment (sync DB URL)
│   └── script.py.mako             # Migration file template
├── tests/
│   ├── conftest.py                # Fixtures, test DB, mock Redis
│   ├── unit/
│   │   ├── test_security.py
│   │   └── test_url_service.py
│   └── integration/
│       ├── test_auth.py
│       ├── test_urls.py
│       └── test_health.py
├── alembic.ini
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
├── pytest.ini
├── .env.example
└── .gitignore
```

---

## Quick Start

### Option A: Docker Compose (Recommended)

```bash
# 1. Clone and enter directory
git clone <repo>
cd url-shortener

# 2. Configure environment
cp .env.example .env
# Edit .env — at minimum set a strong SECRET_KEY:
# openssl rand -hex 32

# 3. Start all services
docker compose up --build

# 4. Run migrations (in a new terminal)
docker compose exec api alembic upgrade head

# 5. Visit API docs
open http://localhost:8000/docs
```

### Option B: Manual Setup

```bash
# Prerequisites: Python 3.12+, PostgreSQL 16, Redis 7

# 1. Create virtual environment
python3.12 -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Create PostgreSQL database
createdb urlshortener

# 4. Configure environment
cp .env.example .env
# Edit .env with your DB credentials and secret key

# 5. Run migrations
alembic upgrade head

# 6. Start the server
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

# 7. Open docs
open http://localhost:8000/docs
```

### Running Tests

```bash
# Install test dependencies (included in requirements.txt)
pip install -r requirements.txt

# Run all tests with coverage
pytest

# Run specific test file
pytest tests/integration/test_auth.py -v

# Run tests matching a pattern
pytest -k "test_login" -v

# Coverage report only (no HTML)
pytest --no-cov-on-fail --cov=app --cov-report=term
```

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_HOSTNAME` | `localhost` | PostgreSQL host |
| `DATABASE_PORT` | `5432` | PostgreSQL port |
| `DATABASE_USERNAME` | `postgres` | PostgreSQL user |
| `DATABASE_PASSWORD` | `postgres` | PostgreSQL password |
| `DATABASE_NAME` | `urlshortener` | Database name |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection URL |
| `SECRET_KEY` | *(required)* | JWT signing key (`openssl rand -hex 32`) |
| `ALGORITHM` | `HS256` | JWT algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Access token TTL |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Refresh token TTL |
| `BASE_URL` | `http://localhost:8000` | Used to build short URLs |
| `ENVIRONMENT` | `development` | `development` or `production` |
| `CORS_ORIGINS` | `http://localhost:3000` | Comma-separated allowed origins |
| `RATE_LIMIT_REQUESTS` | `100` | Max requests per window |
| `RATE_LIMIT_WINDOW_SECONDS` | `60` | Rate limit window size |
| `NANOID_LENGTH` | `8` | Length of auto-generated slugs |

---

## Alembic Migrations

```bash
# Apply all pending migrations
alembic upgrade head

# Generate a new migration from model changes
alembic revision --autogenerate -m "add email_verified column"

# Roll back one migration
alembic downgrade -1

# Roll back to a specific revision
alembic downgrade a1b2c3d4e5f6

# View migration history
alembic history --verbose

# Show current revision
alembic current

# Generate SQL without applying (dry run)
alembic upgrade head --sql
```

> **Rule**: Never use `Base.metadata.create_all()` in production.
> All schema changes go through Alembic — this gives you version history,
> rollback capability, and audit trail.

---

## API Documentation

Interactive docs available at:
- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc

### Endpoints

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| `POST` | `/api/v1/auth/register` | ❌ | Create account |
| `POST` | `/api/v1/auth/login` | ❌ | Get JWT tokens |
| `POST` | `/api/v1/auth/refresh` | ❌ | Rotate tokens |
| `POST` | `/api/v1/auth/logout` | ✅ | Revoke tokens |
| `GET` | `/api/v1/auth/me` | ✅ | Current user |
| `POST` | `/api/v1/urls/` | ✅ | Create short URL |
| `GET` | `/api/v1/urls/` | ✅ | List my URLs |
| `GET` | `/api/v1/urls/{slug}` | ✅ | Get URL details |
| `PATCH` | `/api/v1/urls/{slug}` | ✅ | Update URL |
| `DELETE` | `/api/v1/urls/{slug}` | ✅ | Delete URL |
| `GET` | `/api/v1/analytics/{slug}` | ✅ | Click analytics |
| `GET` | `/api/v1/analytics/top/urls` | ❌ | Top URLs leaderboard |
| `GET` | `/{slug}` | ❌ | **Redirect** (hot path) |
| `GET` | `/health` | ❌ | Liveness probe |
| `GET` | `/health/ready` | ❌ | Readiness probe |

### Example Workflow

```bash
# 1. Register
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"user@example.com","username":"myuser","password":"MyPass1234"}'

# 2. Login
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"user@example.com","password":"MyPass1234"}'
# → {"access_token": "eyJ...", "refresh_token": "eyJ...", ...}

# 3. Create short URL
curl -X POST http://localhost:8000/api/v1/urls/ \
  -H "Authorization: Bearer eyJ..." \
  -H "Content-Type: application/json" \
  -d '{"long_url":"https://very-long-url.com/path?q=value","title":"My Link"}'
# → {"slug": "aB3cD4eF", "short_url": "http://localhost:8000/aB3cD4eF", ...}

# 4. Redirect
curl -L http://localhost:8000/aB3cD4eF
# → 302 → https://very-long-url.com/path?q=value

# 5. Analytics
curl http://localhost:8000/api/v1/analytics/aB3cD4eF \
  -H "Authorization: Bearer eyJ..."
```

---

## Features Deep Dive

### NanoID vs Sequential IDs vs UUID

| Property | Sequential | UUID | NanoID (ours) |
|----------|-----------|------|---------------|
| Length in URL | 7 chars (1M IDs) | 32 chars | **8 chars** |
| Predictable | ✅ (security risk) | ❌ | ❌ |
| Distributed generation | ❌ (needs counter) | ✅ | ✅ |
| Collision at 1B IDs | 0% (sequential) | ~0% | ~0.000001% |
| URL-safe | ❌ (must encode `/`) | ❌ | ✅ |

**Collision math**: 8 chars × 64 alphabet = 64⁸ = 2.8 × 10¹⁴ combinations.
Birthday paradox: expect first collision after √(2.8×10¹⁴) ≈ 16.7M IDs.
At 1M URLs/day, you'd hit 50% collision probability after **47 years**.

### Cache-Aside Pattern

```
Request → Redis GET(slug)
              │
           HIT │ ──────────────────────────► Return long_url (< 1ms)
               │
          MISS └──► PostgreSQL SELECT
                         │
                    Found └──► Redis SET(slug, ttl=3600)
                                    └──────────────────► Return long_url
```

Cache invalidation on update/delete: `Redis DEL url:slug:{slug}`

### JWT Token Strategy

```
Access Token:  TTL=30min  → Used for API auth (short-lived, limits exposure)
Refresh Token: TTL=7days  → Used only to get new access token

Revocation (logout):
  Both JTIs → Redis blocklist with TTL matching token expiry
  Every request: Redis GET blocklist:{jti} → O(1) check
```

### Connection Pooling

```
FastAPI process (1 worker)
    │
    ├── pool_size=10      → 10 persistent connections
    ├── max_overflow=20   → 20 extra connections under burst
    ├── pool_timeout=30s  → Wait max 30s for a free connection
    └── pool_recycle=30m  → Replace connections older than 30min
                           (prevents stale TCP connections)

Total connections per worker: up to 30
With 4 workers: up to 120 connections → configure PostgreSQL's max_connections
```

### Rate Limiting

```
Redis key: ratelimit:ip:{client_ip}
Algorithm: Fixed window with atomic INCR

Request #1 → INCR (count=1) → EXPIRE(60) → Allow
Request #50 → INCR (count=50) → Allow
Request #101 → INCR (count=101) → 429 Too Many Requests

Headers in response:
  X-RateLimit-Limit: 100
  X-RateLimit-Remaining: 50
  Retry-After: 60
```

---

## Scalability Design

### Horizontal Scaling

This app is **stateless** — every request can be served by any replica:
- JWT validation uses the shared `SECRET_KEY` (same on all instances)
- Session state is in Redis (shared across instances)
- Database connections are pooled per-process but PostgreSQL handles concurrent connections

```bash
# Scale to 5 API replicas with Docker Compose
docker compose up --scale api=5
```

In production (Kubernetes):
```yaml
spec:
  replicas: 10  # Scale by changing this number
  # HPA can auto-scale based on CPU/RPS metrics
```

### Database Scaling Strategy

**Phase 1 (current)**: Single PostgreSQL + connection pooling
- Handles ~1,000 req/sec with 10ms latency

**Phase 2**: PgBouncer connection pooler
- Reduces connection overhead
- Handles ~5,000 req/sec

**Phase 3**: Read replicas
- All SELECT queries → replica
- All INSERT/UPDATE → primary
- Handles ~20,000 req/sec

**Phase 4**: Table partitioning
- `url_analytics` partitioned by month (range partitioning)
- Old partitions can be archived or dropped cheaply

**Phase 5** (Bitly/Google scale):
- Shard URLs by `user_id % N_shards` across N PostgreSQL clusters
- Use Vitess or Citus for transparent sharding
- ClickHouse for analytics (columnar, append-only, 1B rows/sec ingestion)

### Redis Scaling

```
Development: Single Redis node
Production:  Redis Cluster (3 primary + 3 replica)
             16384 hash slots distributed across primaries
             Each key maps deterministically to a slot
             Failure of one primary → replica promotes automatically
```

### CDN Integration (Future)

For static short links that never change:
```
Request → CloudFlare CDN → Hit? Return cached redirect
                         → Miss → FastAPI → PostgreSQL → Cache → Return
                                  ↑
                              Set CF Cache-Control header
```

---

## Interview Talking Points

### "Design a URL shortener"

**Functional requirements**:
- Shorten a long URL to an 8-character alias
- Redirect short URL to long URL
- Track click analytics

**Non-functional requirements**:
- 100:1 read/write ratio (redirects >> creates)
- < 10ms p99 for redirects
- 1B URLs stored, 10K redirects/sec

**Key decisions**:

1. **NanoID over sequential**: No central counter, distributed generation, non-guessable
2. **Redis cache**: 95% of redirects are cache hits → 0 DB queries
3. **Async FastAPI**: 10K concurrent connections on a single instance
4. **BackgroundTask for analytics**: Redirect doesn't wait for DB write
5. **PostgreSQL + indexes**: B-tree on `slug` column → O(log n) lookup

### "How would you handle 10M users?"

- **Horizontal scaling**: 10 API replicas behind load balancer
- **Redis Cluster**: Shard cache by key hash
- **PostgreSQL read replicas**: Route SELECTs to replicas
- **PgBouncer**: Pool connections between app and DB
- **CDN**: Cache popular redirects at edge (CloudFlare)
- **Analytics async**: Kafka → Flink → ClickHouse pipeline

### "How does JWT revocation work?"

Standard JWTs can't be invalidated before expiry. Our approach:
1. Each JWT has a `jti` (JWT ID) — a UUID
2. On logout: store `jti` in Redis with TTL = token expiry
3. On every request: check if `jti` is in Redis blocklist
4. O(1) Redis lookup per request — negligible overhead

Alternative: Short access token TTL (5 min) + opaque refresh tokens stored in DB.

### "Why 302 not 301 redirect?"

- **301 Permanent**: Browser caches indefinitely. If you change/delete the URL, users are redirected to the old destination — no way to fix it. Also no analytics.
- **302 Found**: Browser re-requests every time. We get analytics, can update URLs.
- For a mutable URL shortener: always 302.

### "How would you prevent abuse?"

1. **Rate limiting**: Redis per-IP counter (implemented)
2. **Authentication**: All URL creation requires JWT (implemented)
3. **Malware scanning**: Integrate Google Safe Browsing API before creating
4. **Custom alias validation**: Regex allowlist (A-Za-z0-9_-)
5. **Domain blocklist**: Reject known phishing/spam domains

---

## Future Improvements

| Feature | Implementation |
|---------|----------------|
| URL preview page | GET /{slug}+  (inspired by bit.ly) |
| QR code generation | Python `qrcode` library |
| Link-in-bio pages | Multi-URL landing pages |
| Team workspaces | `organizations` table + RBAC |
| Celery workers | Replace BackgroundTasks for reliability |
| Email verification | SendGrid/SES integration |
| Malware scanning | Google Safe Browsing API |
| Analytics export | CSV/JSON download endpoint |
| Webhooks | Notify on click events via HTTP |
| GraphQL API | Strawberry GraphQL alongside REST |
| Kafka integration | Click events → Kafka → ClickHouse |
| MaxMind GeoIP | Real country detection from IP |
| Password-protected links | Optional password on redirect |
| A/B testing links | Split traffic between destinations |
