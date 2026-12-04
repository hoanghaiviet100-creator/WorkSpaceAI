from concurrent.futures import ThreadPoolExecutor
import time
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
import pytest

from backend import cli
from backend.api.rate_limit import limiter
from backend.core.config import settings
from backend.main import app
from backend.providers.llm_provider import llm_provider
from backend.repositories import account_repository as accounts
from backend.services import quota_service as quota

PASSWORD = "correct-horse-battery"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "quota.db"))
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "gemini_api_key", "test-gemini-key-123456")
    monkeypatch.setattr(settings, "quota_enabled", True)
    monkeypatch.setattr(settings, "gemini_free_rpd", 250)
    monkeypatch.setattr(settings, "gemini_free_rpm", 10)
    monkeypatch.setattr(settings, "quota_expected_users", 10)
    monkeypatch.setattr(settings, "quota_headroom", 0.2)
    monkeypatch.setattr(settings, "quota_queue_wait_seconds", 0.0)
    limiter.reset()
    quota.reset_gate()
    return TestClient(app)


def user(email="a@example.com"):
    return accounts.register(email, "A", PASSWORD, email_verified=True)


def signed_in(client, email="a@example.com"):
    uid = user(email)
    token = accounts.issue_session(uid, True)
    return uid, {"Authorization": f"Bearer {token}"}


def test_fair_share_math(env):
    assert (quota.pool_cap(), quota.fair_share(), quota.user_rpm()) == (200, 20, 2)


def test_user_is_capped_and_others_are_unaffected(env):
    a, b = user("a@example.com"), user("b@example.com")
    for _ in range(20):
        quota.reserve(a)
    with pytest.raises(quota.QuotaExceeded) as exc:
        quota.reserve(a)
    assert exc.value.retry_after > 0 and "20" in exc.value.message
    quota.reserve(b)  # b still has their own share
    assert quota.status(a)["remaining"] == 0 and quota.status(b)["remaining"] == 19


def test_project_pool_is_never_exceeded(env, monkeypatch):
    monkeypatch.setattr(settings, "quota_expected_users", 1)  # one user could claim the whole pool
    monkeypatch.setattr(settings, "gemini_free_rpd", 10)
    monkeypatch.setattr(settings, "quota_headroom", 0.0)
    a, b = user("a@example.com"), user("b@example.com")
    quota.set_daily_limit(a, 100)  # generous personal override
    quota.set_daily_limit(b, 100)
    for _ in range(10):
        quota.reserve(a)
    with pytest.raises(quota.QuotaExceeded):
        quota.reserve(b)  # pool empty even though b has personal headroom


def test_bonus_extends_allowance_and_refund_restores_it(env):
    a = user()
    quota.set_daily_limit(a, 1)
    quota.reserve(a)
    with pytest.raises(quota.QuotaExceeded):
        quota.reserve(a)
    quota.grant_bonus(a, 2)
    first = quota.reserve(a)
    assert first.source == "bonus" and quota.status(a)["bonus"] == 1
    quota.refund(first)
    assert quota.status(a)["bonus"] == 2
    daily = quota.reserve(accounts.register("c@example.com", "C", PASSWORD, email_verified=True))
    quota.refund(daily)
    assert quota.status(daily.account_id)["used"] == 0


def test_concurrent_requests_cannot_overshoot_the_limit(env):
    a = user()
    quota.set_daily_limit(a, 5)

    def attempt(_):
        try:
            quota.reserve(a)
            return True
        except quota.QuotaExceeded:
            return False

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(attempt, range(24)))
    assert sum(results) == 5


def test_allowance_resets_on_the_next_pacific_day(env, monkeypatch):
    a = user()
    quota.set_daily_limit(a, 1)
    quota.reserve(a)
    with pytest.raises(quota.QuotaExceeded):
        quota.reserve(a)
    real = time.time()
    monkeypatch.setattr(quota.time, "time", lambda: real + 26 * 3600)
    quota.reserve(a)  # new day


def test_rate_gate_limits_per_user_and_per_project(env):
    a, b = user("a@example.com"), user("b@example.com")
    quota.acquire_rate_slot(a)
    quota.acquire_rate_slot(a)  # user_rpm == 2
    with pytest.raises(quota.QuotaExceeded) as exc:
        quota.acquire_rate_slot(a)
    assert exc.value.kind == "rate"
    quota.acquire_rate_slot(b)


def test_preference_overlays_status_and_requires_gemini_config(env, monkeypatch):
    uid, headers = signed_in(env)
    assert env.get("/api/runtime").json()["engine_mode"] == "ollama"  # anonymous: server default
    r = env.put("/api/runtime/preference", json={"provider": "gemini"}, headers=headers)
    assert r.status_code == 200 and r.json()["engine_mode"] == "gemini" and r.json()["quota"]["limit"] == 20
    mine = env.get("/api/runtime", headers=headers).json()
    assert mine["engine_mode"] == "gemini" and mine["preferred_provider"] == "gemini"
    other = signed_in(env, "b@example.com")[1]
    assert env.get("/api/runtime", headers=other).json()["engine_mode"] == "ollama"  # per-user, not global
    assert env.put("/api/runtime/preference", json={"provider": "nope"}, headers=headers).status_code == 422
    monkeypatch.setattr(settings, "gemini_api_key", "")
    assert env.put("/api/runtime/preference", json={"provider": "gemini"}, headers=headers).status_code == 409
    assert env.put("/api/runtime/preference", json={"provider": "default"}, headers=headers).status_code == 200


class _Ok:
    status_code = 200

    @staticmethod
    def json():
        return {"candidates": [{"content": {"parts": [{"text": '{"subject": "Xin nghỉ học", "body": "Em xin phép nghỉ."}'}]}}]}


def _workspace(env, headers):
    wid = str(uuid4())
    assert env.post("/api/workspaces", json={"id": wid, "name": "W"}, headers=headers).status_code == 201
    return {**headers, "X-Workspace-ID": wid}


def test_gemini_calls_are_metered_and_blocked_at_the_limit(env, monkeypatch):
    uid, headers = signed_in(env)
    headers = _workspace(env, headers)
    assert env.put("/api/runtime/preference", json={"provider": "gemini"}, headers=headers).status_code == 200
    quota.set_daily_limit(uid, 2)
    calls = []
    monkeypatch.setattr(httpx, "post", lambda *a, **k: calls.append(1) or _Ok())
    monkeypatch.setattr(quota, "acquire_rate_slot", lambda account_id: None)
    for _ in range(2):
        r = env.post("/api/email/generate", json={"prompt": "gửi mail xin nghỉ học"}, headers=headers)
        assert r.status_code == 200, r.text
    blocked = env.post("/api/email/generate", json={"prompt": "gửi mail xin nghỉ học"}, headers=headers)
    assert blocked.status_code == 429 and blocked.json()["code"] == "QUOTA_EXCEEDED"
    assert int(blocked.headers["Retry-After"]) > 0
    assert len(calls) == 2  # the third request never reached Google
    assert quota.status(uid)["used"] == 2


def test_local_model_is_not_metered(env, monkeypatch):
    uid, headers = signed_in(env)
    called = []
    monkeypatch.setattr(llm_provider, "call_ollama", lambda *a, **k: called.append(1) or None)
    headers = _workspace(env, headers)
    env.post("/api/email/generate", json={"prompt": "gửi mail xin nghỉ học"}, headers=headers)
    assert quota.status(uid)["used"] == 0


def test_timeout_before_google_responds_is_not_billed(env, monkeypatch):
    uid, headers = signed_in(env)
    headers = _workspace(env, headers)
    env.put("/api/runtime/preference", json={"provider": "gemini"}, headers=headers)
    monkeypatch.setattr(quota, "acquire_rate_slot", lambda account_id: None)

    def boom(*a, **k):
        raise httpx.ConnectTimeout("no route")

    monkeypatch.setattr(httpx, "post", boom)
    env.post("/api/email/generate", json={"prompt": "gửi mail xin nghỉ học"}, headers=headers)
    assert quota.status(uid)["used"] == 0


def test_quota_endpoint_and_cli(env, capsys):
    uid, headers = signed_in(env)
    assert env.get("/api/runtime/quota", headers=headers).json()["limit"] == 20
    assert env.get("/api/runtime/quota").status_code == 401
    assert cli.main(["quota-grant", "a@example.com", "7"]) == 0
    assert cli.main(["quota-limit", "a@example.com", "3"]) == 0
    status = env.get("/api/runtime/quota", headers=headers).json()
    assert status["limit"] == 3 and status["bonus"] == 7
    cli.main(["quota-limit", "a@example.com", "default"])
    assert env.get("/api/runtime/quota", headers=headers).json()["limit"] == 20
    quota.reserve(uid)
    cli.main(["quota-usage"])
    assert "a@example.com: 1 used" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["quota-grant", "ghost@example.com", "1"])


def test_migration_5_adds_preference_column_to_old_catalogs(tmp_path, monkeypatch):
    import pathlib
    import sqlite3
    path = tmp_path / "old.db"
    monkeypatch.setattr(settings, "sqlite_db_path", str(path))
    migrations = pathlib.Path(accounts.__file__).resolve().parents[1] / "database/migrations"
    db = sqlite3.connect(path)
    for name in sorted(p.name for p in migrations.glob("00[1-4]_*.sql")):
        db.executescript((migrations / name).read_text())
    db.commit()
    db.close()
    assert accounts.account_by_email("nobody@example.com") is None  # opens catalog, runs migration 5
    with accounts.catalog() as c:
        assert c.execute("SELECT max(version) FROM workspace_migrations").fetchone()[0] == 5
