import pytest
from fastapi.testclient import TestClient

from backend.api.rate_limit import limiter
from backend.core.config import DEFAULT_OAUTH_TOKEN_SECRET, Settings, settings, validate_production_settings
from backend.main import app
from backend.repositories import account_repository as accounts


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "hardening.db"))
    limiter.reset()
    yield TestClient(app)
    limiter.reset()


def test_production_rejects_default_or_short_secret():
    with pytest.raises(RuntimeError):
        validate_production_settings(Settings(app_env="production", oauth_token_secret=DEFAULT_OAUTH_TOKEN_SECRET))
    with pytest.raises(RuntimeError):
        validate_production_settings(Settings(app_env="production", oauth_token_secret="short"))
    validate_production_settings(Settings(app_env="production", oauth_token_secret="x" * 40))
    validate_production_settings(Settings(app_env="development", oauth_token_secret=DEFAULT_OAUTH_TOKEN_SECRET))


def test_login_code_is_single_use_and_expires(client, monkeypatch):
    user = accounts.register("a@example.com", "A", "correct-horse-battery")
    code = accounts.create_login_code(user, True)
    assert accounts.redeem_login_code(code)
    assert accounts.redeem_login_code(code) is None
    expired = accounts.create_login_code(user, True)
    monkeypatch.setattr(accounts.time, "time", lambda: 10**10)
    assert accounts.redeem_login_code(expired) is None


def test_exchange_rejects_bad_code(client):
    assert client.post("/api/auth/oauth/exchange", json={"code": "x" * 32}).status_code == 401


def test_failed_logins_are_locked_out_then_success_blocked(client):
    client.post("/api/auth/register", json={"email": "b@example.com", "name": "B", "password": "correct-horse-battery"})
    bad = {"email": "b@example.com", "password": "wrong"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=bad).status_code == 401
    locked = client.post("/api/auth/login", json={**bad, "password": "correct-horse-battery"})
    assert locked.status_code == 429 and "Retry-After" in locked.headers


def test_successful_login_clears_failures(client):
    client.post("/api/auth/register", json={"email": "c@example.com", "name": "C", "password": "correct-horse-battery"})
    for _ in range(3):
        client.post("/api/auth/login", json={"email": "c@example.com", "password": "wrong"})
    assert client.post("/api/auth/login", json={"email": "c@example.com", "password": "correct-horse-battery"}).status_code == 200
    for _ in range(4):
        assert client.post("/api/auth/login", json={"email": "c@example.com", "password": "wrong"}).status_code == 401


def test_register_is_rate_limited(client):
    codes = [client.post("/api/auth/register", json={"email": f"u{i}@example.com", "name": "U", "password": "correct-horse-battery"}).status_code
             for i in range(6)]
    assert codes[:5] == [201] * 5 and codes[5] == 429
