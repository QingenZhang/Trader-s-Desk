"""HTTP with timeout, retries with exponential backoff and a client-side rate limiter (spec 3 step 2)."""

from __future__ import annotations

import time
from typing import Any, Callable

import requests


class RateLimiter:
    """At most `per_minute` calls per minute, spaced evenly. Clock and sleep are injectable for tests."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.interval = 60.0 / per_minute
        self.clock = clock
        self.sleep = sleep
        self._next = None

    def wait(self) -> None:
        now = self.clock()
        if self._next is not None and now < self._next:
            self.sleep(self._next - now)
            now = self._next
        self._next = now + self.interval


class HttpError(RuntimeError):
    def __init__(self, status: int | None, message: str, body: str = ""):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.body = body


def get_json(
    url: str,
    params: dict[str, Any],
    *,
    limiter: RateLimiter | None = None,
    retries: int = 3,
    timeout: float = 30,
    session: requests.Session | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """GET a JSON document. Retries connection errors, 429 and 5xx; 4xx fails at once."""
    sess = session or requests
    attempt = 0
    while True:
        if limiter:
            limiter.wait()
        try:
            resp = sess.get(url, params=params, timeout=timeout)
        except requests.RequestException as exc:
            if attempt >= retries:
                raise HttpError(None, f"{type(exc).__name__}: {exc}") from exc
        else:
            if resp.status_code == 200:
                return resp.json()
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if not retryable or attempt >= retries:
                raise HttpError(resp.status_code, resp.reason or "error", resp.text[:2000])
        sleep(2 ** attempt)
        attempt += 1
