"""Integration tests for URL shortener endpoints."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
class TestCreateURL:
    async def test_create_url_success(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        response = await client.post("/api/v1/urls/", json=url_payload, headers=auth_headers)
        assert response.status_code == 201
        data = response.json()
        assert "slug" in data
        assert "short_url" in data
        assert data["long_url"] == url_payload["long_url"]
        assert data["title"] == url_payload["title"]
        assert data["is_active"] is True
        assert data["click_count"] == 0

    async def test_create_url_unauthenticated(self, client: AsyncClient, url_payload: dict):
        response = await client.post("/api/v1/urls/", json=url_payload)
        assert response.status_code == 401

    async def test_create_url_with_custom_alias(
        self, client: AsyncClient, auth_headers: dict
    ):
        payload = {
            "long_url": "https://example.com",
            "custom_alias": "my-custom-alias",
        }
        response = await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        assert response.status_code == 201
        data = response.json()
        assert data["slug"] == "my-custom-alias"
        assert data["is_custom_alias"] is True

    async def test_create_url_duplicate_alias(
        self, client: AsyncClient, auth_headers: dict
    ):
        payload = {"long_url": "https://example.com", "custom_alias": "duplicate"}
        first = await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        response = await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        # Same user, alias and destination: the existing URL is returned
        assert response.status_code == 201
        assert response.json() == first.json()
        listed = await client.get("/api/v1/urls/", headers=auth_headers)
        assert listed.json()["total"] == 1

    async def test_create_url_alias_taken_by_other_user(
        self, client: AsyncClient, auth_headers: dict
    ):
        payload = {"long_url": "https://example.com", "custom_alias": "not-yours"}
        await client.post("/api/v1/urls/", json=payload, headers=auth_headers)

        other = {"email": "other@example.com", "password": "TestPass1"}
        await client.post("/api/v1/auth/register", json={**other, "username": "other"})
        login = await client.post("/api/v1/auth/login", json=other)
        response = await client.post(
            "/api/v1/urls/",
            json=payload,
            headers={"Authorization": f"Bearer {login.json()['access_token']}"},
        )
        assert response.status_code == 409

    async def test_create_url_alias_of_deleted_url_conflicts(
        self, client: AsyncClient, auth_headers: dict
    ):
        payload = {"long_url": "https://example.com", "custom_alias": "deleted"}
        await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        await client.delete("/api/v1/urls/deleted", headers=auth_headers)
        response = await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        assert response.status_code == 409

    async def test_create_url_alias_of_expired_url_conflicts(
        self, client: AsyncClient, auth_headers: dict
    ):
        soon = datetime.now(UTC) + timedelta(seconds=2)
        payload = {"long_url": "https://example.com", "custom_alias": "expired"}
        created = await client.post(
            "/api/v1/urls/",
            json={**payload, "expires_at": soon.isoformat()},
            headers=auth_headers,
        )
        assert created.status_code == 201
        await asyncio.sleep(2.1)
        response = await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        assert response.status_code == 409

    async def test_create_url_alias_taken_by_other_url(
        self, client: AsyncClient, auth_headers: dict
    ):
        await client.post(
            "/api/v1/urls/",
            json={"long_url": "https://a.com", "custom_alias": "taken"},
            headers=auth_headers,
        )
        response = await client.post(
            "/api/v1/urls/",
            json={"long_url": "https://b.com", "custom_alias": "taken"},
            headers=auth_headers,
        )
        assert response.status_code == 409

    async def test_create_url_invalid_long_url(
        self, client: AsyncClient, auth_headers: dict
    ):
        response = await client.post(
            "/api/v1/urls/",
            json={"long_url": "not-a-url"},
            headers=auth_headers,
        )
        assert response.status_code == 422

    async def test_create_url_deduplication(
        self, client: AsyncClient, auth_headers: dict
    ):
        """Same user shortening the same URL should return the same slug."""
        payload = {"long_url": "https://same-url.com/path"}
        r1 = await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        r2 = await client.post("/api/v1/urls/", json=payload, headers=auth_headers)
        assert r1.status_code == 201
        assert r2.status_code in (200, 201)
        assert r1.json()["slug"] == r2.json()["slug"]

    async def test_create_url_invalid_custom_alias_chars(
        self, client: AsyncClient, auth_headers: dict
    ):
        response = await client.post(
            "/api/v1/urls/",
            json={"long_url": "https://example.com", "custom_alias": "has spaces!"},
            headers=auth_headers,
        )
        assert response.status_code == 422


@pytest.mark.asyncio
class TestListURLs:
    async def test_list_urls_empty(self, client: AsyncClient, auth_headers: dict):
        response = await client.get("/api/v1/urls/", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()
        assert data["items"] == []
        assert data["total"] == 0

    async def test_list_urls_with_data(
        self, client: AsyncClient, auth_headers: dict
    ):
        for i in range(3):
            await client.post(
                "/api/v1/urls/",
                json={"long_url": f"https://example.com/{i}"},
                headers=auth_headers,
            )
        response = await client.get("/api/v1/urls/", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 3
        assert len(data["items"]) == 3

    async def test_list_urls_pagination(
        self, client: AsyncClient, auth_headers: dict
    ):
        for i in range(5):
            await client.post(
                "/api/v1/urls/",
                json={"long_url": f"https://example.com/page/{i}"},
                headers=auth_headers,
            )
        response = await client.get(
            "/api/v1/urls/", params={"page": 1, "size": 2}, headers=auth_headers
        )
        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 2
        assert data["pages"] == 3


@pytest.mark.asyncio
class TestGetURL:
    async def test_get_url_success(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        create_resp = await client.post(
            "/api/v1/urls/", json=url_payload, headers=auth_headers
        )
        slug = create_resp.json()["slug"]
        response = await client.get(f"/api/v1/urls/{slug}", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["slug"] == slug

    async def test_get_url_not_found(self, client: AsyncClient, auth_headers: dict):
        response = await client.get("/api/v1/urls/doesnotexist", headers=auth_headers)
        assert response.status_code == 404


@pytest.mark.asyncio
class TestUpdateURL:
    async def test_update_url_title(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        create_resp = await client.post(
            "/api/v1/urls/", json=url_payload, headers=auth_headers
        )
        slug = create_resp.json()["slug"]

        response = await client.patch(
            f"/api/v1/urls/{slug}",
            json={"title": "Updated Title"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["title"] == "Updated Title"

    async def test_update_url_deactivate(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        create_resp = await client.post(
            "/api/v1/urls/", json=url_payload, headers=auth_headers
        )
        slug = create_resp.json()["slug"]

        response = await client.patch(
            f"/api/v1/urls/{slug}",
            json={"is_active": False},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["is_active"] is False

    @pytest.mark.parametrize(
        "changes",
        [{"title": "New"}, {"long_url": "https://new.example.com"}, {"is_active": False}],
    )
    async def test_update_without_expiry_preserves_it(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict, changes: dict
    ):
        expiry = datetime.now(UTC) + timedelta(days=10)
        created = await client.post(
            "/api/v1/urls/",
            json={**url_payload, "expires_at": expiry.isoformat()},
            headers=auth_headers,
        )
        url = f"/api/v1/urls/{created.json()['slug']}"
        response = await client.patch(url, json=changes, headers=auth_headers)
        assert response.status_code == 200
        assert datetime.fromisoformat(response.json()["expires_at"]) == expiry
        stored = await client.get(url, headers=auth_headers)
        assert datetime.fromisoformat(stored.json()["expires_at"]) == expiry

    async def test_update_applies_new_expiry(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        created = await client.post("/api/v1/urls/", json=url_payload, headers=auth_headers)
        url = f"/api/v1/urls/{created.json()['slug']}"
        expiry = datetime.now(UTC) + timedelta(days=5)
        response = await client.patch(
            url, json={"expires_at": expiry.isoformat()}, headers=auth_headers
        )
        assert response.status_code == 200
        assert datetime.fromisoformat(response.json()["expires_at"]) == expiry

    async def test_update_null_expiry_clears_it(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        created = await client.post("/api/v1/urls/", json=url_payload, headers=auth_headers)
        slug = created.json()["slug"]
        assert created.json()["expires_at"] is not None
        url = f"/api/v1/urls/{slug}"
        response = await client.patch(url, json={"expires_at": None}, headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["expires_at"] is None
        # Later edits must not bring an expiry back
        response = await client.patch(url, json={"title": "Kept"}, headers=auth_headers)
        assert response.json()["expires_at"] is None
        redirect = await client.get(f"/{slug}", follow_redirects=False)
        assert redirect.status_code == 302

    async def test_update_past_expiry_is_rejected(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        created = await client.post("/api/v1/urls/", json=url_payload, headers=auth_headers)
        url = f"/api/v1/urls/{created.json()['slug']}"
        past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        response = await client.patch(url, json={"expires_at": past}, headers=auth_headers)
        assert response.status_code == 410
        stored = await client.get(url, headers=auth_headers)
        assert stored.json()["expires_at"] == created.json()["expires_at"]


@pytest.mark.asyncio
class TestDeleteURL:
    async def test_delete_url_success(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        create_resp = await client.post(
            "/api/v1/urls/", json=url_payload, headers=auth_headers
        )
        slug = create_resp.json()["slug"]

        response = await client.delete(f"/api/v1/urls/{slug}", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["success"] is True

    async def test_delete_url_not_found(self, client: AsyncClient, auth_headers: dict):
        response = await client.delete("/api/v1/urls/notfound", headers=auth_headers)
        assert response.status_code == 404


@pytest.mark.asyncio
class TestRedirect:
    async def test_redirect_success(
        self, client: AsyncClient, auth_headers: dict, url_payload: dict
    ):
        create_resp = await client.post(
            "/api/v1/urls/", json=url_payload, headers=auth_headers
        )
        slug = create_resp.json()["slug"]

        # Don't follow redirects — check the 302 response directly
        response = await client.get(f"/{slug}", follow_redirects=False)
        assert response.status_code == 302
        assert url_payload["long_url"] in response.headers["location"]

    async def test_redirect_not_found(self, client: AsyncClient):
        response = await client.get("/nonexistentslug99", follow_redirects=False)
        assert response.status_code == 404
