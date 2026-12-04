from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from backend.core.config import settings
from backend.core.schemas import EmailFSMState
from backend.main import app
from backend.repositories import account_repository as accounts
from backend.services import oauth_service
from backend.services.oauth_service import OAuthProfile


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "oauth_accounts.db"))
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")
    monkeypatch.setattr(settings, "oauth_frontend_url", "http://localhost:5173")
    monkeypatch.setattr(settings, "oauth_backend_url", "http://localhost:8000")
    monkeypatch.setattr(settings, "google_client_id", "google-id")
    monkeypatch.setattr(settings, "google_client_secret", "google-secret")
    monkeypatch.setattr(settings, "facebook_app_id", "fb-id")
    monkeypatch.setattr(settings, "facebook_app_secret", "fb-secret")
    monkeypatch.setattr(settings, "apple_client_id", "com.workspaceai.web")
    monkeypatch.setattr(settings, "apple_team_id", "TEAM123")
    monkeypatch.setattr(settings, "apple_key_id", "KEY123")
    monkeypatch.setattr(settings, "apple_private_key", "unused-in-mock")
    return TestClient(app)


def _redeem(client, frag) -> str:
    resp = client.post("/api/auth/oauth/exchange", json={"code": frag["oauth_code"][0]})
    assert resp.status_code == 200
    return resp.json()["token"]


def _extract_fragment_params(location: str) -> dict[str, list[str]]:
    parsed = urlparse(location)
    return parse_qs(parsed.fragment)


def test_oauth_providers_endpoint(client):
    resp = client.get("/api/auth/providers")
    assert resp.status_code == 200
    data = resp.json()
    assert data == {
        "google": {"configured": True},
        "facebook": {"configured": True},
        "apple": {"configured": True},
    }


def test_google_oauth_authorizes_gmail_and_dispatches_via_backend(client, monkeypatch):
    # 1. Start Google OAuth -> redirects to Google with gmail.send & offline consent
    start = client.get("/api/auth/oauth/google/start", follow_redirects=False)
    assert start.status_code == 302
    loc = start.headers["location"]
    assert "accounts.google.com/o/oauth2/v2/auth" in loc
    assert "gmail.send" in loc
    assert "access_type=offline" in loc
    state = parse_qs(urlparse(loc).query)["state"][0]

    # 2. Mock token + userinfo exchange
    monkeypatch.setattr(
        oauth_service,
        "exchange_code_and_fetch_profile",
        lambda provider, code, callback_url, user_json=None, **_: OAuthProfile(
            provider="google",
            provider_user_id="g-user-1",
            email="student@gmail.com",
            name="Student Google",
            access_token="access-xyz",
            refresh_token="refresh-xyz",
            scope="openid email profile https://www.googleapis.com/auth/gmail.send",
            expires_at=9999999999,
            email_verified=True,
        ),
    )
    cb = client.get(f"/api/auth/oauth/google/callback?code=auth-code&state={state}", follow_redirects=False)
    assert cb.status_code == 302
    frag = _extract_fragment_params(cb.headers["location"])
    assert "oauth_token" not in frag
    token = _redeem(client, frag)
    assert frag["provider"] == ["google"]
    assert frag["gmail_send"] == ["1"]

    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["gmail_send_authorized"] is True
    assert me.json()["auth_providers"] == ["google"]

    # 3. Create workspace & draft -> approve -> send uses gmail_oauth & Gmail API
    ws_id = str(uuid4())
    assert client.post("/api/workspaces", headers=headers, json={"id": ws_id, "name": "Mail"}).status_code == 201
    ws_headers = {**headers, "X-Workspace-ID": ws_id}

    conn = client.get("/api/email/connection", headers=headers)
    assert conn.status_code == 200
    assert conn.json()["mode"] == "gmail_oauth"
    assert conn.json()["gmail_oauth_authorized"] is True

    draft_res = client.post(
        "/api/email/draft",
        headers=ws_headers,
        json={
            "workspace_id": ws_id,
            "recipients": "lecturer@university.edu",
            "subject": "Weekly update",
            "body": "Completed milestone 1.",
        },
    )
    assert draft_res.status_code == 200, draft_res.text
    draft_id = draft_res.json()["id"]

    sent_calls = []

    def fake_send_gmail(access_token, sender_email, msg, recipients, subject, body):
        sent_calls.append((access_token, sender_email, recipients, subject, body))
        return EmailFSMState.SENT, None

    monkeypatch.setattr(oauth_service, "send_via_gmail_api", fake_send_gmail)

    approved = client.post(
        f"/api/email/{draft_id}/approve",
        headers=ws_headers,
        json={"user_confirmed": True},
    )
    assert approved.status_code == 200
    assert approved.json()["dispatch_mode"] == "gmail_oauth"
    digest = approved.json()["sha256_digest"]

    dispatched = client.post(
        f"/api/email/{draft_id}/send",
        headers=ws_headers,
        params={"reviewed_digest": digest},
    )
    assert dispatched.status_code == 200
    body = dispatched.json()
    assert body["status"] == "SENT"
    assert body["dispatch_mode"] == "gmail_oauth"
    assert body["sender"] == "student@gmail.com"
    assert len(sent_calls) == 1
    assert sent_calls[0][0] == "access-xyz"

    # Duplicate send blocked by FSM
    dup = client.post(
        f"/api/email/{draft_id}/send",
        headers=ws_headers,
        params={"reviewed_digest": digest},
    )
    assert dup.status_code == 409


def test_facebook_and_apple_login_without_gmail_use_local_mock(client, monkeypatch):
    # Facebook start + GET callback
    fb_start = client.get("/api/auth/oauth/facebook/start", follow_redirects=False)
    assert fb_start.status_code == 302
    assert "facebook.com/v20.0/dialog/oauth" in fb_start.headers["location"]
    fb_state = parse_qs(urlparse(fb_start.headers["location"]).query)["state"][0]

    monkeypatch.setattr(
        oauth_service,
        "exchange_code_and_fetch_profile",
        lambda provider, code, callback_url, user_json=None, **_: OAuthProfile(
            provider="facebook",
            provider_user_id="fb-99",
            email="fbuser@example.com",
            name="FB User",
            access_token="fb-token",
        ),
    )
    fb_cb = client.get(f"/api/auth/oauth/facebook/callback?code=fb-code&state={fb_state}", follow_redirects=False)
    assert fb_cb.status_code == 302
    fb_frag = _extract_fragment_params(fb_cb.headers["location"])
    assert fb_frag["gmail_send"] == ["0"]
    fb_headers = {"Authorization": f"Bearer {_redeem(client, fb_frag)}"}
    assert client.get("/api/auth/me", headers=fb_headers).json()["gmail_send_authorized"] is False

    # Apple start + POST form_post callback
    ap_start = client.get("/api/auth/oauth/apple/start", follow_redirects=False)
    assert ap_start.status_code == 302
    assert "appleid.apple.com/auth/authorize" in ap_start.headers["location"]
    ap_state = parse_qs(urlparse(ap_start.headers["location"]).query)["state"][0]

    monkeypatch.setattr(
        oauth_service,
        "exchange_code_and_fetch_profile",
        lambda provider, code, callback_url, user_json=None, **_: OAuthProfile(
            provider="apple",
            provider_user_id="apple-sub-1",
            email="appleuser@example.com",
            name="Apple User",
        ),
    )
    ap_cb = client.post(
        "/api/auth/oauth/apple/callback",
        data={"code": "apple-code", "state": ap_state},
        follow_redirects=False,
    )
    assert ap_cb.status_code == 302
    ap_frag = _extract_fragment_params(ap_cb.headers["location"])
    assert ap_frag["provider"] == ["apple"]
    assert ap_frag["gmail_send"] == ["0"]
    ap_headers = {"Authorization": f"Bearer {_redeem(client, ap_frag)}"}

    # Verify non-Google account falls back to local_mock (no gmail_oauth)
    ws_id = str(uuid4())
    assert client.post("/api/workspaces", headers=ap_headers, json={"id": ws_id, "name": "Notes"}).status_code == 201
    ws_headers = {**ap_headers, "X-Workspace-ID": ws_id}
    draft = client.post(
        "/api/email/draft",
        headers=ws_headers,
        json={"workspace_id": ws_id, "recipients": "prof@example.org", "subject": "Hi", "body": "Body"},
    ).json()
    approved = client.post(f"/api/email/{draft['id']}/approve", headers=ws_headers, json={"user_confirmed": True}).json()
    assert approved["dispatch_mode"] == "local_mock"
