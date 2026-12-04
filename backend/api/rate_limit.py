"""In-memory sliding-window rate limiting for authentication endpoints.

Single-process only (matches the single-SQLite deployment). Use a shared store
such as Redis if the API is ever run with several workers.
"""
from collections import defaultdict, deque
import threading
import time

from fastapi import HTTPException, Request

from backend.core.config import settings


class RateLimiter:
    def __init__(self):
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, window: float, now: float) -> deque[float]:
        hits = self._hits[key]
        while hits and hits[0] <= now - window:
            hits.popleft()
        if not hits:
            self._hits.pop(key, None)
            return self._hits[key]
        return hits

    def blocked(self, key: str, limit: int, window: float) -> float:
        """Seconds until the key may retry (0 when under the limit). Does not record a hit."""
        now = time.monotonic()
        with self._lock:
            hits = self._prune(key, window, now)
            return max(0.0, hits[0] + window - now) if len(hits) >= limit else 0.0

    def hit(self, key: str, window: float) -> None:
        now = time.monotonic()
        with self._lock:
            self._prune(key, window, now).append(now)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            self._hits.pop(key, None) if key else self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    if settings.trust_proxy:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[-1].strip() or "unknown"
    return request.client.host if request.client else "unknown"


def _reject(retry_after: float) -> None:
    seconds = max(1, int(retry_after) + 1)
    raise HTTPException(429, "Too many attempts. Please try again later.", headers={"Retry-After": str(seconds)})


def throttle(scope: str, limit: int, window: float):
    """FastAPI dependency: count every request per client IP against a limit."""
    def dependency(request: Request) -> None:
        if not settings.rate_limit_enabled:
            return
        key = f"{scope}:{client_ip(request)}"
        wait = limiter.blocked(key, limit, window)
        if wait:
            _reject(wait)
        limiter.hit(key, window)
    return dependency


# Failed-login lockout per (ip, email) so one attacker cannot lock out the real owner.
LOGIN_FAIL_LIMIT = 5
LOGIN_FAIL_WINDOW = 15 * 60


def _login_key(request: Request, email: str) -> str:
    return f"login-fail:{client_ip(request)}:{email}"


def check_login_allowed(request: Request, email: str) -> None:
    if not settings.rate_limit_enabled:
        return
    wait = limiter.blocked(_login_key(request, email), LOGIN_FAIL_LIMIT, LOGIN_FAIL_WINDOW)
    if wait:
        _reject(wait)


def record_login_failure(request: Request, email: str) -> None:
    limiter.hit(_login_key(request, email), LOGIN_FAIL_WINDOW)


def clear_login_failures(request: Request, email: str) -> None:
    limiter.reset(_login_key(request, email))
