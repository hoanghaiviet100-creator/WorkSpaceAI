"""OAuth 2.0 login (Google with gmail.send, Facebook, Apple) and Gmail API dispatch."""
from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import json
import time
from typing import Optional
from urllib.parse import urlencode

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa, utils
import httpx

from backend.core.config import settings
from backend.core.schemas import EmailFSMState
from backend.repositories import account_repository as accounts

SUPPORTED_PROVIDERS = ("google", "facebook", "apple")
GOOGLE_GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"


class OAuthError(Exception):
    """Raised when an OAuth provider flow or token exchange fails."""


@dataclass
class OAuthProfile:
    provider: str
    provider_user_id: str
    email: str
    name: str
    access_token: str = ""
    refresh_token: str = ""
    scope: str = ""
    expires_at: int = 0
    # True only when the provider itself asserts the address is verified.
    email_verified: bool = False


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode_jwt_payload(jwt_token: str) -> dict:
    parts = jwt_token.split(".")
    if len(parts) < 2:
        return {}
    payload_b64 = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return {}


def _is_true(value) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


APPLE_ISSUER = "https://appleid.apple.com"
APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"
_jwks_cache: dict = {"keys": [], "fetched": 0.0}


def _apple_jwks(force: bool = False) -> list[dict]:
    if force or not _jwks_cache["keys"] or time.time() - _jwks_cache["fetched"] > 3600:
        try:
            resp = httpx.get(APPLE_JWKS_URL, timeout=10.0)
            resp.raise_for_status()
            _jwks_cache.update(keys=resp.json().get("keys", []), fetched=time.time())
        except (httpx.HTTPError, ValueError) as exc:
            raise OAuthError("Could not fetch Apple signing keys.") from exc
    return _jwks_cache["keys"]


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def verify_apple_id_token(id_token: str, expected_nonce: str = "") -> dict:
    """Verify an Apple identity token: RS256 signature, issuer, audience, expiry and nonce."""
    parts = id_token.split(".")
    if len(parts) != 3:
        raise OAuthError("Apple identity token is malformed.")
    try:
        header = json.loads(_b64url_decode(parts[0]))
        signature = _b64url_decode(parts[2])
    except (ValueError, UnicodeDecodeError) as exc:
        raise OAuthError("Apple identity token is malformed.") from exc
    if header.get("alg") != "RS256":
        raise OAuthError("Apple identity token uses an unsupported algorithm.")
    key = next((k for k in _apple_jwks() if k.get("kid") == header.get("kid")), None)
    if key is None:  # keys may have rotated
        key = next((k for k in _apple_jwks(force=True) if k.get("kid") == header.get("kid")), None)
    if key is None or key.get("kty") != "RSA":
        raise OAuthError("Apple identity token signing key is unknown.")
    public_key = rsa.RSAPublicNumbers(
        int.from_bytes(_b64url_decode(key["e"]), "big"), int.from_bytes(_b64url_decode(key["n"]), "big")
    ).public_key()
    try:
        public_key.verify(signature, f"{parts[0]}.{parts[1]}".encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    except Exception as exc:
        raise OAuthError("Apple identity token signature is invalid.") from exc
    claims = _decode_jwt_payload(id_token)
    if claims.get("iss") != APPLE_ISSUER:
        raise OAuthError("Apple identity token has the wrong issuer.")
    aud = claims.get("aud")
    if settings.apple_client_id.strip() not in (aud if isinstance(aud, list) else [aud]):
        raise OAuthError("Apple identity token has the wrong audience.")
    if int(claims.get("exp") or 0) <= int(time.time()):
        raise OAuthError("Apple identity token has expired.")
    if expected_nonce and not secrets.compare_digest(str(claims.get("nonce") or ""), expected_nonce):
        raise OAuthError("Apple identity token nonce mismatch.")
    return claims


def oauth_providers_status() -> dict[str, dict[str, bool]]:
    return {
        "google": {
            "configured": bool(
                settings.google_client_id.strip() and settings.google_client_secret.strip()
            )
        },
        "facebook": {
            "configured": bool(
                settings.facebook_app_id.strip() and settings.facebook_app_secret.strip()
            )
        },
        "apple": {
            "configured": bool(
                settings.apple_client_id.strip()
                and settings.apple_team_id.strip()
                and settings.apple_key_id.strip()
                and settings.apple_private_key.strip()
            )
        },
    }


def new_pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, S256 code_challenge) per RFC 7636."""
    verifier = secrets.token_urlsafe(64)
    return verifier, _b64url(hashlib.sha256(verifier.encode("ascii")).digest())


def new_nonce() -> str:
    return secrets.token_urlsafe(32)


def build_authorize_url(provider: str, state: str, callback_url: str,
                        code_challenge: str = "", nonce: str = "") -> str:
    if provider == "google":
        params = {
            "client_id": settings.google_client_id.strip(),
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": f"openid email profile {GOOGLE_GMAIL_SEND_SCOPE}",
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
        if code_challenge:
            params.update(code_challenge=code_challenge, code_challenge_method="S256")
        return f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"

    if provider == "facebook":
        params = {
            "client_id": settings.facebook_app_id.strip(),
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "email,public_profile",
            "state": state,
        }
        return f"https://www.facebook.com/v20.0/dialog/oauth?{urlencode(params)}"

    if provider == "apple":
        params = {
            "client_id": settings.apple_client_id.strip(),
            "redirect_uri": callback_url,
            "response_type": "code",
            "response_mode": "form_post",
            "scope": "name email",
            "state": state,
        }
        if nonce:
            params["nonce"] = nonce
        return f"https://appleid.apple.com/auth/authorize?{urlencode(params)}"

    raise OAuthError(f"Unsupported OAuth provider: {provider}")


def _build_apple_client_secret() -> str:
    pem_raw = settings.apple_private_key.strip().replace("\\n", "\n")
    private_key = serialization.load_pem_private_key(pem_raw.encode("utf-8"), password=None)
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "ES256", "kid": settings.apple_key_id.strip()}, separators=(",", ":")).encode("utf-8"))
    claims = _b64url(
        json.dumps(
            {
                "iss": settings.apple_team_id.strip(),
                "iat": now,
                "exp": now + 300,
                "aud": "https://appleid.apple.com",
                "sub": settings.apple_client_id.strip(),
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return f"{header}.{claims}.{_b64url(raw_sig)}"


def exchange_code_and_fetch_profile(
    provider: str,
    code: str,
    callback_url: str,
    user_json: Optional[str] = None,
    code_verifier: str = "",
    nonce: str = "",
) -> OAuthProfile:
    now = int(time.time())
    with httpx.Client(timeout=20.0) as client:
        if provider == "google":
            tok_resp = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": settings.google_client_id.strip(),
                    "client_secret": settings.google_client_secret.strip(),
                    "redirect_uri": callback_url,
                    "grant_type": "authorization_code",
                    **({"code_verifier": code_verifier} if code_verifier else {}),
                },
            )
            if tok_resp.status_code >= 400:
                raise OAuthError("Google token exchange failed.")
            tok = tok_resp.json()
            access_token = tok.get("access_token", "")
            if not access_token:
                raise OAuthError("Google did not return an access token.")
            user_resp = client.get(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if user_resp.status_code >= 400:
                raise OAuthError("Failed to fetch Google user profile.")
            info = user_resp.json()
            sub = str(info.get("sub") or "")
            email = str(info.get("email") or "").strip().lower()
            if not sub or not email:
                raise OAuthError("Google account did not provide an email address.")
            return OAuthProfile(
                provider="google",
                provider_user_id=sub,
                email=email,
                name=str(info.get("name") or email.split("@")[0]),
                access_token=access_token,
                refresh_token=str(tok.get("refresh_token") or ""),
                scope=str(tok.get("scope") or ""),
                expires_at=now + int(tok.get("expires_in") or 3600),
                email_verified=_is_true(info.get("email_verified")),
            )

        if provider == "facebook":
            tok_resp = client.get(
                "https://graph.facebook.com/v20.0/oauth/access_token",
                params={
                    "client_id": settings.facebook_app_id.strip(),
                    "client_secret": settings.facebook_app_secret.strip(),
                    "redirect_uri": callback_url,
                    "code": code,
                },
            )
            if tok_resp.status_code >= 400:
                raise OAuthError("Facebook token exchange failed.")
            tok = tok_resp.json()
            access_token = tok.get("access_token", "")
            if not access_token:
                raise OAuthError("Facebook did not return an access token.")
            user_resp = client.get(
                "https://graph.facebook.com/v20.0/me",
                params={"fields": "id,name,email", "access_token": access_token},
            )
            if user_resp.status_code >= 400:
                raise OAuthError("Failed to fetch Facebook user profile.")
            info = user_resp.json()
            fb_id = str(info.get("id") or "")
            if not fb_id:
                raise OAuthError("Facebook profile did not include a user ID.")
            email = str(info.get("email") or f"fb-{fb_id}@users.facebook.local").strip().lower()
            return OAuthProfile(
                provider="facebook",
                provider_user_id=fb_id,
                email=email,
                name=str(info.get("name") or f"Facebook User {fb_id}"),
                access_token=access_token,
                expires_at=now + int(tok.get("expires_in") or 3600),
            )

        if provider == "apple":
            client_secret = _build_apple_client_secret()
            tok_resp = client.post(
                "https://appleid.apple.com/auth/token",
                data={
                    "client_id": settings.apple_client_id.strip(),
                    "client_secret": client_secret,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": callback_url,
                },
            )
            if tok_resp.status_code >= 400:
                raise OAuthError("Apple token exchange failed.")
            tok = tok_resp.json()
            claims = verify_apple_id_token(str(tok.get("id_token") or ""), nonce)
            sub = str(claims.get("sub") or "")
            if not sub:
                raise OAuthError("Apple identity token did not include a subject.")
            email = str(claims.get("email") or f"apple-{sub[:12]}@privaterelay.appleid.local").strip().lower()
            display_name = ""
            if user_json:
                try:
                    parsed = json.loads(user_json)
                    name_obj = parsed.get("name") or {}
                    display_name = " ".join(
                        p for p in (name_obj.get("firstName"), name_obj.get("lastName")) if p
                    ).strip()
                except ValueError:
                    pass
            return OAuthProfile(
                provider="apple",
                provider_user_id=sub,
                email=email,
                name=display_name or email.split("@")[0],
                access_token=str(tok.get("access_token") or ""),
                refresh_token=str(tok.get("refresh_token") or ""),
                expires_at=now + int(tok.get("expires_in") or 3600),
                email_verified=bool(claims.get("email")) and _is_true(claims.get("email_verified")),
            )

    raise OAuthError(f"Unsupported OAuth provider: {provider}")


def refresh_google_access_token(account_id: str) -> Optional[tuple[str, str]]:
    tok = accounts.get_oauth_token(account_id, "google")
    if not tok or "gmail.send" not in tok["scope"]:
        return None
    now = int(time.time())
    if tok["access_token"] and tok["expires_at"] > now + 60:
        return tok["access_token"], tok["sender_email"]
    if not tok["refresh_token"]:
        return None
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": settings.google_client_id.strip(),
                    "client_secret": settings.google_client_secret.strip(),
                    "refresh_token": tok["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
        if resp.status_code >= 400:
            return None
        data = resp.json()
        new_access = str(data.get("access_token") or "")
        if not new_access:
            return None
        new_expires = now + int(data.get("expires_in") or 3600)
        new_scope = str(data.get("scope") or tok["scope"])
        accounts.save_oauth_token(
            account_id=account_id,
            provider="google",
            access_token=new_access,
            refresh_token=str(data.get("refresh_token") or ""),
            scope=new_scope,
            expires_at=new_expires,
            sender_email=tok["sender_email"],
        )
        return new_access, tok["sender_email"]
    except httpx.HTTPError:
        return None


def send_via_gmail_api(
    access_token: str,
    sender_email: str,
    msg: MIMEMultipart,
    recipients: list[str],
    subject: str,
    body: str,
) -> tuple[EmailFSMState, Optional[str]]:
    msg["From"] = sender_email
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain", "utf-8"))
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {access_token}"},
                json={"raw": raw},
            )
        if 200 <= resp.status_code < 300:
            return EmailFSMState.SENT, None
        if resp.status_code in (401, 403):
            return (
                EmailFSMState.FAILED,
                "Gmail send permission expired or revoked. Please sign in with Google again.",
            )
        return EmailFSMState.FAILED, f"Gmail API error ({resp.status_code}): {resp.text[:200]}"
    except (httpx.TimeoutException, httpx.TransportError):
        return EmailFSMState.DELIVERY_UNKNOWN, "DELIVERY_UNKNOWN: Gmail API handoff was not confirmed."
