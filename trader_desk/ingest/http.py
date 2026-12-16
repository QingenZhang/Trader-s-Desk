"""HTTP with timeout, retries with exponential backoff and a client-side rate limiter (spec 3 step 2)."""

from __future__ import annotations

import time
from typing import Any, Callable

import requests

from trader_desk.progress import say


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


def _api_message(body: str) -> str:
    """FRED puts the reason in JSON: {"error_code": 400, "error_message": "Bad Request. ..."}."""
    try:
        import json
        doc = json.loads(body)
        return str(doc.get("error_message") or doc.get("message") or "")[:500]
    except (ValueError, AttributeError):
        return body.strip()[:300]


class HttpError(RuntimeError):
    def __init__(self, status: int | None, message: str, body: str = ""):
        detail = _api_message(body) if body else ""
        super().__init__(f"HTTP {status}: {message}" + (f" ({detail})" if detail and detail != message else ""))
        self.status = status
        self.body = body


def get_json(
    url: str,
    params: dict[str, Any],
    *,
    limiter: RateLimiter | None = None,
    retries: int = 3,
    timeout: float | tuple[float, float] = (10, 90),
    label: str = "",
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
            problem = type(exc).__name__
            if attempt >= retries:
                raise HttpError(None, f"{problem} after {retries + 1} tries: {exc}") from exc
        else:
            if resp.status_code == 200:
                return resp.json()
            retryable = resp.status_code == 429 or resp.status_code >= 500
            if not retryable or attempt >= retries:
                raise HttpError(resp.status_code, resp.reason or "error", resp.text[:2000])
            problem = f"HTTP {resp.status_code}"
        say("    %s: %s, retry %d of %d in %ds", label or url, problem, attempt + 1, retries, 2 ** attempt)
        sleep(2 ** attempt)
        attempt += 1
