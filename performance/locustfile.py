"""
Locust scenarios. Select one by class name:

  locust -f performance/locustfile.py URLShortenerUser   # Everyone on ONE account
  locust -f performance/locustfile.py SharedIPUser       # One account per virtual user

URLShortenerUser needs LOCUST_EMAIL and LOCUST_PASSWORD. SharedIPUser registers
its own throwaway accounts, so raise RATE_LIMIT_REGISTER_IP on the target for
more than 10 users. All virtual users run on one machine and share its IP.

Optional environment variables:
  LOCUST_WAIT_MIN / LOCUST_WAIT_MAX   Think time in seconds (default 1 / 2)
  LOCUST_RAMP=5,10,20,40              Step through these user counts,
  LOCUST_RAMP_STEP_SECONDS=15         holding each for this long

A 429 is the limiter working, not an error. It is reported under its own name
("Create URL [429]") so that it skews neither failures nor latency.
"""

import os
import uuid

from gevent.lock import Semaphore
from locust import HttpUser, LoadTestShape, between, task
from locust.exception import StopUser


class _CreateURLUser(HttpUser):
    abstract = True
    wait_time = between(
        float(os.getenv("LOCUST_WAIT_MIN", "1")),
        float(os.getenv("LOCUST_WAIT_MAX", "2")),
    )

    def login(self, email: str, password: str):
        with self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
            name="Login",
            catch_response=True,
        ) as response:
            if response.status_code != 200:
                response.failure(f"Login failed: HTTP {response.status_code}")
                raise StopUser()

            try:
                self.access_token = response.json()["access_token"]
            except (ValueError, KeyError):
                response.failure("Login response did not contain access_token")
                raise StopUser()

    @task
    def create_short_url(self):
        """Create a unique short URL."""
        payload = {
            "long_url": f"https://example.com/locust-test/{uuid.uuid4().hex}",
            "title": "Locust Performance Test",
        }
        headers = {"Authorization": f"Bearer {self.access_token}"}

        with self.client.post(
            "/api/v1/urls/",
            json=payload,
            headers=headers,
            name="Create URL",
            catch_response=True,
        ) as response:
            if response.status_code == 429:
                response.request_meta["name"] = "Create URL [429]"
                if "Retry-After" in response.headers:
                    response.success()
                else:
                    response.failure("429 without Retry-After header")
            elif response.status_code != 201:
                response.failure(f"URL creation failed: HTTP {response.status_code}")
            else:
                try:
                    if not response.json().get("slug"):
                        response.failure("Response did not contain a slug")
                except ValueError:
                    response.failure("Invalid JSON response")


class URLShortenerUser(_CreateURLUser):
    """All virtual users share one account, so they share one user quota."""

    # One login for everybody: simultaneous logins to a single account would
    # measure brute-force protection instead of URL creation.
    _login_lock = Semaphore()
    _shared_token: str | None = None

    def on_start(self):
        email = os.getenv("LOCUST_EMAIL")
        password = os.getenv("LOCUST_PASSWORD")
        if not email or not password:
            raise RuntimeError(
                "Set LOCUST_EMAIL and LOCUST_PASSWORD environment variables."
            )
        with self._login_lock:
            if URLShortenerUser._shared_token is None:
                self.login(email, password)
                URLShortenerUser._shared_token = self.access_token
        self.access_token = URLShortenerUser._shared_token


class SharedIPUser(_CreateURLUser):
    """Separate accounts behind one IP; each should get its full user quota."""

    def on_start(self):
        name = f"locust_{uuid.uuid4().hex[:12]}"
        email, password = f"{name}@example.com", uuid.uuid4().hex + "A1"
        with self.client.post(
            "/api/v1/auth/register",
            json={"email": email, "username": name, "password": password},
            name="Register",
            catch_response=True,
        ) as response:
            if response.status_code != 201:
                response.failure(f"Registration failed: HTTP {response.status_code}")
                raise StopUser()
        self.login(email, password)


# Locust uses a shape whenever one is defined, so only define it on request.
if os.getenv("LOCUST_RAMP"):

    class SteppedRamp(LoadTestShape):
        steps = [int(users) for users in os.environ["LOCUST_RAMP"].split(",")]
        step_seconds = int(os.getenv("LOCUST_RAMP_STEP_SECONDS", "15"))

        def tick(self):
            step = int(self.get_run_time() // self.step_seconds)
            if step >= len(self.steps):
                return None
            return self.steps[step], 10
