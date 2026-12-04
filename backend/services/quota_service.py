"""Per-user quota and rate gating for the shared Gemini key.

Fair share: ``floor(RPD * (1 - headroom) / expected_users)`` requests per Pacific-time day (the same
clock Google uses to reset RPD). Extra capacity comes only from an admin override or ``bonus_units``
(granted now, purchased later). The free allowance can never exceed the project-wide pool.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import math
import threading
import time
from zoneinfo import ZoneInfo

from backend.api.rate_limit import RateLimiter
from backend.core.config import settings
from backend.repositories import account_repository as accounts

PACIFIC = ZoneInfo("America/Los_Angeles")

class QuotaExceeded(Exception):
    """Deliberately not an LLMProviderError so broad provider-error handlers cannot swallow it."""

    def __init__(self, message: str, *, retry_after: int = 0, kind: str = "daily"):
        super().__init__(message)
        self.message, self.retry_after, self.kind = message, retry_after, kind


@dataclass(frozen=True)
class Reservation:
    usage_id: int
    units: int
    source: str
    account_id: str


def day_key(now: float | None = None) -> str:
    return datetime.fromtimestamp(now or time.time(), PACIFIC).strftime("%Y-%m-%d")


def seconds_until_reset(now: float | None = None) -> int:
    local = datetime.fromtimestamp(now or time.time(), PACIFIC)
    midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((midnight - local).total_seconds()))


def pool_cap() -> int:
    return max(0, math.floor(settings.gemini_free_rpd * (1 - settings.quota_headroom)))


def fair_share() -> int:
    return pool_cap() // settings.quota_expected_users


def user_rpm() -> int:
    """Per-user requests/minute: twice the even split of the usable project RPM, at least 1."""
    usable = settings.gemini_free_rpm * (1 - settings.quota_headroom)
    return max(1, math.ceil(usable * 2 / settings.quota_expected_users))


def _quota_row(db, account_id):
    row = db.execute("SELECT daily_limit, bonus_units FROM account_quota WHERE account_id=?", (account_id,)).fetchone()
    return (row["daily_limit"], row["bonus_units"]) if row else (None, 0)


def status(account_id: str) -> dict:
    day = day_key()
    with accounts.catalog() as db:
        override, bonus = _quota_row(db, account_id)
        used = db.execute("SELECT COALESCE(SUM(units),0) FROM ai_usage WHERE account_id=? AND day=? AND source='daily'",
                          (account_id, day)).fetchone()[0]
        pool_used = db.execute("SELECT COALESCE(SUM(units),0) FROM ai_usage WHERE day=? AND source='daily'",
                               (day,)).fetchone()[0]
    limit = override if override is not None else fair_share()
    remaining_daily = max(0, min(limit - used, pool_cap() - pool_used))
    return {
        "limit": limit, "used": used, "bonus": bonus,
        "remaining": remaining_daily + bonus,
        "resets_in_seconds": seconds_until_reset(),
        "pool_remaining": max(0, pool_cap() - pool_used),
    }


def reserve(account_id: str, units: int = 1, action: str = "", model: str = "") -> Reservation:
    """Atomically take ``units`` from the user's allowance (or bonus balance); raise QuotaExceeded if none."""
    day, now = day_key(), int(time.time())
    with accounts.catalog() as db:
        db.execute("BEGIN IMMEDIATE")  # serialise concurrent reservations across workers
        override, bonus = _quota_row(db, account_id)
        used = db.execute("SELECT COALESCE(SUM(units),0) FROM ai_usage WHERE account_id=? AND day=? AND source='daily'",
                          (account_id, day)).fetchone()[0]
        pool_used = db.execute("SELECT COALESCE(SUM(units),0) FROM ai_usage WHERE day=? AND source='daily'",
                               (day,)).fetchone()[0]
        limit = override if override is not None else fair_share()
        if used + units <= limit and pool_used + units <= pool_cap():
            source = "daily"
        elif bonus >= units:
            source = "bonus"
            db.execute("UPDATE account_quota SET bonus_units=bonus_units-? WHERE account_id=?", (units, account_id))
        else:
            if used + units <= limit:
                raise QuotaExceeded("The shared Gemini allowance is used up for today. Try again after the reset "
                                    "or switch to the local model.", retry_after=seconds_until_reset())
            raise QuotaExceeded(f"You have used your {limit} daily Gemini requests. Switch to the local model "
                                "or try again after the reset.", retry_after=seconds_until_reset())
        cur = db.execute("INSERT INTO ai_usage(account_id,day,units,source,action,model,ts) VALUES(?,?,?,?,?,?,?)",
                         (account_id, day, units, source, action, model, now))
        return Reservation(cur.lastrowid, units, source, account_id)


def refund(reservation: Reservation) -> None:
    """Give units back when the call never reached Google (timeout/connection failure)."""
    with accounts.catalog() as db:
        if db.execute("DELETE FROM ai_usage WHERE id=?", (reservation.usage_id,)).rowcount and reservation.source == "bonus":
            db.execute("UPDATE account_quota SET bonus_units=bonus_units+? WHERE account_id=?",
                       (reservation.units, reservation.account_id))


def grant_bonus(account_id: str, units: int) -> int:
    with accounts.catalog() as db:
        db.execute("INSERT INTO account_quota(account_id,bonus_units) VALUES(?,?) "
                   "ON CONFLICT(account_id) DO UPDATE SET bonus_units=MAX(0,bonus_units+?)", (account_id, max(0, units), units))
        return db.execute("SELECT bonus_units FROM account_quota WHERE account_id=?", (account_id,)).fetchone()[0]


def set_daily_limit(account_id: str, limit: int | None) -> None:
    with accounts.catalog() as db:
        db.execute("INSERT INTO account_quota(account_id,daily_limit) VALUES(?,?) "
                   "ON CONFLICT(account_id) DO UPDATE SET daily_limit=?", (account_id, limit, limit))


def usage_today() -> list[dict]:
    with accounts.catalog() as db:
        rows = db.execute("""SELECT a.email, COALESCE(SUM(CASE WHEN u.source='daily' THEN u.units END),0) AS used,
                                    COALESCE(SUM(CASE WHEN u.source='bonus' THEN u.units END),0) AS bonus_used
                             FROM ai_usage u JOIN accounts a ON a.id=u.account_id WHERE u.day=?
                             GROUP BY a.email ORDER BY used DESC""", (day_key(),)).fetchall()
        return [dict(r) for r in rows]


# ---- request-rate gate (project RPM and a per-user burst limit) -------------------

_gate = RateLimiter()
_gate_lock = threading.Lock()


def reset_gate() -> None:
    _gate.reset()


def acquire_rate_slot(account_id: str) -> None:
    """Block (up to quota_queue_wait_seconds) until both the project and the user have an RPM slot."""
    project_limit = max(1, math.floor(settings.gemini_free_rpm * (1 - settings.quota_headroom)))
    deadline = time.monotonic() + settings.quota_queue_wait_seconds
    while True:
        with _gate_lock:
            wait_user = _gate.blocked(f"user:{account_id}", user_rpm(), 60)
            wait_all = _gate.blocked("project", project_limit, 60)
            if not wait_user and not wait_all:
                _gate.hit(f"user:{account_id}", 60)
                _gate.hit("project", 60)
                return
        wait = max(wait_user, wait_all)
        if time.monotonic() + wait > deadline:
            raise QuotaExceeded("Too many AI requests right now. Please wait a moment and try again.",
                                retry_after=int(wait) + 1, kind="rate")
        time.sleep(min(wait, 1.0) + 0.05)
