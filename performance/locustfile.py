
import os
import uuid

from locust import HttpUser, between, task
from locust.exception import StopUser


class URLShortenerUser(HttpUser):
    wait_time = between(1, 2)

    def on_start(self):
        """Authenticate once when a virtual user starts."""

        email = os.getenv("LOCUST_EMAIL")
        password = os.getenv("LOCUST_PASSWORD")

        if not email or not password:
            raise RuntimeError(
                "Set LOCUST_EMAIL and LOCUST_PASSWORD environment variables."
            )

        with self.client.post(
            "/api/v1/auth/login",
            json={
                "email": email,
                "password": password,
            },
            name="Login",
            catch_response=True,
        ) as response:

            if response.status_code != 200:
                response.failure(
                    f"Login failed: HTTP {response.status_code}"
                )
                raise StopUser()

            try:
                token = response.json()["access_token"]
            except (ValueError, KeyError):
                response.failure("Login response did not contain access_token")
                raise StopUser()

            self.access_token = token

    @task
    def create_short_url(self):
        """Create a unique short URL."""

        unique_id = uuid.uuid4().hex

        payload = {
            "long_url": f"https://example.com/locust-test/{unique_id}",
            "title": "Locust Performance Test",
        }

        headers = {
            "Authorization": f"Bearer {self.access_token}"
        }

        with self.client.post(
            "/api/v1/urls/",
            json=payload,
            headers=headers,
            name="Create URL",
            catch_response=True,
        ) as response:

            if response.status_code != 201:
                response.failure(
                    f"URL creation failed: HTTP {response.status_code}"
                )
            else:
                try:
                    data = response.json()
                    if not data.get("slug"):
                        response.failure("Response did not contain a slug")
                except ValueError:
                    response.failure("Invalid JSON response")
