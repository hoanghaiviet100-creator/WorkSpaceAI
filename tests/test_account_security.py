import base64
import json
import re
import time
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient
import pytest

from backend import cli
from backend.api.rate_limit import limiter
from backend.core.config import settings
from backend.main import app
from backend.repositories import account_repository as accounts
from backend.services import oauth_service, system_mailer
from backend.services.oauth_service import OAuthError, OAuthProfile

PASSWORD = "correct-horse-battery"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "security.db"))
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")
    monkeypatch.setattr(settings, "oauth_frontend_url", "http://localhost:5173")
    limiter.reset()
    system_mailer.outbox.clear()
    return TestClient(app)


def register(client, email="u@example.com"):
    r = client.post("/api/auth/register", json={"email": email, "name": "U", "password": PASSWORD})
    assert r.status_code == 201, r.text
    return r.json()["token"]


def mailed_token(key):
    match = re.search(rf"{key}=([\w-]+)", system_mailer.outbox[-1]["body"])
    assert match
    return match.group(1)


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_email_verification_flow_and_gate(client, monkeypatch):
    monkeypatch.setattr(settings, "require_email_verification", True)
    token = register(client)
    me = client.get("/api/auth/me", headers=auth(token)).json()
    assert me["email_verified"] is False and me["email_verification_required"] is True
    gated = client.get("/api/workspaces", headers=auth(token))
    assert gated.status_code == 403
    assert client.post("/api/auth/verify-email", json={"token": "x" * 32}).status_code == 400
    verify = mailed_token("verify_email")
    assert client.post("/api/auth/verify-email", json={"token": verify}).status_code == 200
    assert client.post("/api/auth/verify-email", json={"token": verify}).status_code == 400  # single use
    assert client.get("/api/workspaces", headers=auth(token)).status_code == 200


def test_resend_verification_voids_previous_link(client):
    token = register(client)
    first = mailed_token("verify_email")
    assert client.post("/api/auth/resend-verification", headers=auth(token)).status_code == 200
    second = mailed_token("verify_email")
    assert first != second
    assert client.post("/api/auth/verify-email", json={"token": first}).status_code == 400
    assert client.post("/api/auth/verify-email", json={"token": second}).status_code == 200


def test_forgot_password_does_not_enumerate_and_reset_revokes_sessions(client):
    old = register(client)
    system_mailer.outbox.clear()
    unknown = client.post("/api/auth/forgot-password", json={"email": "nobody@example.com"})
    known = client.post("/api/auth/forgot-password", json={"email": "u@example.com"})
    assert unknown.status_code == known.status_code == 202 and unknown.json() == known.json()
    assert [m["to"] for m in system_mailer.outbox] == ["u@example.com"]
    reset = mailed_token("reset_password")
    assert client.post("/api/auth/reset-password", json={"token": reset, "password": "short"}).status_code == 422
    done = client.post("/api/auth/reset-password", json={"token": reset, "password": "brand-new-passphrase"})
    assert done.status_code == 200
    assert client.get("/api/auth/me", headers=auth(old)).status_code == 401  # old session revoked
    assert client.post("/api/auth/reset-password", json={"token": reset, "password": "another-passphrase-1"}).status_code == 400
    assert client.post("/api/auth/login", json={"email": "u@example.com", "password": PASSWORD}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "u@example.com", "password": "brand-new-passphrase"}).status_code == 200


def test_forgot_password_is_throttled_per_address(client):
    register(client)
    system_mailer.outbox.clear()
    for _ in range(5):
        assert client.post("/api/auth/forgot-password", json={"email": "u@example.com"}).status_code == 202
    assert len([m for m in system_mailer.outbox if "Reset" in m["subject"]]) == 3


def test_change_password_revokes_other_sessions(client):
    first = register(client)
    second = client.post("/api/auth/login", json={"email": "u@example.com", "password": PASSWORD}).json()["token"]
    bad = client.post("/api/auth/change-password", headers=auth(first),
                      json={"current_password": "wrong", "new_password": "brand-new-passphrase"})
    assert bad.status_code == 400
    ok = client.post("/api/auth/change-password", headers=auth(first),
                     json={"current_password": PASSWORD, "new_password": "brand-new-passphrase"})
    assert ok.status_code == 200
    fresh = ok.json()["token"]
    assert client.get("/api/auth/me", headers=auth(first)).status_code == 401
    assert client.get("/api/auth/me", headers=auth(second)).status_code == 401
    assert client.get("/api/auth/me", headers=auth(fresh)).status_code == 200


def test_oauth_unverified_email_cannot_take_over_existing_account(client):
    accounts.register("victim@example.com", "V", PASSWORD, email_verified=True)
    with pytest.raises(accounts.AccountLinkError):
        accounts.find_or_create_oauth_account("facebook", "fb1", "victim@example.com", "Evil", email_verified=False)
    assert accounts.user_auth_providers(accounts.account_by_email("victim@example.com")["id"]) == []


def test_oauth_verified_link_neutralises_unverified_preregistration(client):
    attacker_token = register(client, "victim@example.com")  # attacker pre-registers, unverified
    account_id = accounts.find_or_create_oauth_account("google", "g1", "victim@example.com", "V", email_verified=True)
    assert account_id == accounts.account_by_email("victim@example.com")["id"]
    assert client.get("/api/auth/me", headers=auth(attacker_token)).status_code == 401
    assert client.post("/api/auth/login", json={"email": "victim@example.com", "password": PASSWORD}).status_code == 401
    assert accounts.account_by_email("victim@example.com")["email_verified"] == 1


def test_oauth_new_account_inherits_provider_verification(client):
    fb = accounts.find_or_create_oauth_account("facebook", "f2", "new@example.com", "N", email_verified=False)
    gg = accounts.find_or_create_oauth_account("google", "g2", "new2@example.com", "N", email_verified=True)
    assert accounts.session_user(accounts.issue_session(fb, True))["email_verified"] == 0
    assert accounts.session_user(accounts.issue_session(gg, True))["email_verified"] == 1


def test_oauth_start_sends_pkce_and_nonce_and_stores_verifier(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "gid")
    monkeypatch.setattr(settings, "google_client_secret", "gsecret")
    resp = client.get("/api/auth/oauth/google/start", follow_redirects=False)
    query = parse_qs(urlparse(resp.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    saved = accounts.consume_oauth_state(query["state"][0], "google")
    verifier, challenge = saved["code_verifier"], query["code_challenge"][0]
    expected = base64.urlsafe_b64encode(__import__("hashlib").sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expected and saved["nonce"]


def test_callback_forwards_verifier_and_provider_verification(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "gid")
    monkeypatch.setattr(settings, "google_client_secret", "gsecret")
    state = parse_qs(urlparse(client.get("/api/auth/oauth/google/start", follow_redirects=False)
                              .headers["location"]).query)["state"][0]
    seen = {}

    def fake(**kwargs):
        seen.update(kwargs)
        return OAuthProfile("google", "gx", "pkce@example.com", "P", email_verified=True)

    monkeypatch.setattr(oauth_service, "exchange_code_and_fetch_profile", fake)
    cb = client.get(f"/api/auth/oauth/google/callback?code=c&state={state}", follow_redirects=False)
    assert "oauth_code=" in cb.headers["location"] and seen["code_verifier"]


def test_callback_reports_link_refusal(client, monkeypatch):
    monkeypatch.setattr(settings, "facebook_app_id", "id")
    monkeypatch.setattr(settings, "facebook_app_secret", "secret")
    accounts.register("taken@example.com", "T", PASSWORD, email_verified=True)
    state = parse_qs(urlparse(client.get("/api/auth/oauth/facebook/start", follow_redirects=False)
                              .headers["location"]).query)["state"][0]
    monkeypatch.setattr(oauth_service, "exchange_code_and_fetch_profile",
                        lambda **kw: OAuthProfile("facebook", "f9", "taken@example.com", "X"))
    cb = client.get(f"/api/auth/oauth/facebook/callback?code=c&state={state}", follow_redirects=False)
    assert "auth_error=" in cb.headers["location"] and "already%20exists" in cb.headers["location"]


# ---- Apple id_token verification -------------------------------------------------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@pytest.fixture
def apple(monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = key.public_key().public_numbers()
    jwk = {"kty": "RSA", "kid": "k1", "n": _b64(numbers.n.to_bytes(256, "big")),
           "e": _b64(numbers.e.to_bytes(3, "big"))}
    monkeypatch.setattr(oauth_service, "_apple_jwks", lambda force=False: [jwk])
    monkeypatch.setattr(settings, "apple_client_id", "com.example.web")

    def make(signing_key=key, **overrides):
        claims = {"iss": "https://appleid.apple.com", "aud": "com.example.web", "sub": "001",
                  "exp": int(time.time()) + 300, "nonce": "n1", **overrides}
        head = _b64(json.dumps({"alg": "RS256", "kid": "k1"}).encode())
        body = _b64(json.dumps(claims).encode())
        sig = signing_key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{_b64(sig)}"
    return make


def test_apple_token_accepts_valid(apple):
    assert oauth_service.verify_apple_id_token(apple(), "n1")["sub"] == "001"


@pytest.mark.parametrize("override", [{"iss": "https://evil.example"}, {"aud": "other"},
                                      {"exp": 1}, {"nonce": "different"}])
def test_apple_token_rejects_bad_claims(apple, override):
    with pytest.raises(OAuthError):
        oauth_service.verify_apple_id_token(apple(**override), "n1")


def test_apple_token_rejects_forged_signature(apple):
    forger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(OAuthError):
        oauth_service.verify_apple_id_token(apple(signing_key=forger), "n1")


def test_apple_token_rejects_alg_none(apple):
    head = _b64(json.dumps({"alg": "none", "kid": "k1"}).encode())
    body = _b64(json.dumps({"iss": "https://appleid.apple.com", "aud": "com.example.web", "sub": "1",
                            "exp": int(time.time()) + 300}).encode())
    with pytest.raises(OAuthError):
        oauth_service.verify_apple_id_token(f"{head}.{body}.", "")


# ---- admin CLI -------------------------------------------------------------------

def test_cli_admin_lifecycle(client, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(PASSWORD + "\n"))
    assert cli.main(["create-admin", "Boss@Example.com", "--password-stdin"]) == 0
    me = client.post("/api/auth/login", json={"email": "boss@example.com", "password": PASSWORD}).json()["token"]
    assert client.get("/api/auth/me", headers=auth(me)).json()["is_admin"] is True
    assert client.get("/api/auth/me", headers=auth(me)).json()["email_verified"] is True
    with pytest.raises(SystemExit):
        cli.main(["demote", "boss@example.com"])  # last admin
    register(client, "second@example.com")
    cli.main(["promote", "second@example.com"])
    cli.main(["demote", "boss@example.com"])
    assert accounts.list_admins() == ["second@example.com"]
    with pytest.raises(SystemExit):
        cli.main(["promote", "ghost@example.com"])


def test_cli_rejects_short_password(client, monkeypatch):
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("short\n"))
    with pytest.raises(SystemExit):
        cli.main(["create-admin", "a@example.com", "--password-stdin"])


def test_migration_grandfathers_existing_accounts(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    monkeypatch.setattr(settings, "sqlite_db_path", str(path))
    migrations = __import__("pathlib").Path(accounts.__file__).resolve().parents[1] / "database/migrations"
    db = sqlite3.connect(path)
    for name in ("001_owned_workspaces.sql", "002_oauth_accounts.sql", "003_oauth_login_codes.sql"):
        db.executescript((migrations / name).read_text())
    db.execute("INSERT INTO accounts(id,email,name,salt,password_hash) VALUES('1','old@example.com','O',x'00',x'00')")
    db.commit(); db.close()
    assert accounts.account_by_email("old@example.com")["email_verified"] == 1


def test_emailed_links_expire_after_15_minutes(client, monkeypatch):
    user = accounts.register("ttl@example.com", "T", PASSWORD)
    real_now = time.time()
    for purpose in ("verify_email", "reset_password"):
        for minutes, valid in ((14, True), (16, False)):
            token = accounts.create_auth_token(user, purpose)  # created at the real current time
            with monkeypatch.context() as patch:
                patch.setattr(accounts.time, "time", lambda m=minutes: real_now + m * 60)
                assert (accounts.consume_auth_token(token, purpose) == user) is valid
