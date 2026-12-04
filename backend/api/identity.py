from typing import Annotated, Optional
import sqlite3
from urllib.parse import quote
from uuid import UUID
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
import re

from backend.api import rate_limit
from backend.core.config import settings
from backend.repositories import account_repository as accounts
from backend.services import oauth_service, system_mailer

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")
bearer = HTTPBearer(auto_error=False)


def current_session_user(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    """Valid session, even if the email is still unverified (used by /auth/* self-service routes)."""
    user = accounts.session_user(credentials.credentials) if credentials else None
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    return dict(user)


def current_user(user: Annotated[dict, Depends(current_session_user)]):
    if settings.require_email_verification and not user["email_verified"]:
        raise HTTPException(403, "Verify your email address to continue.")
    return user


SessionUser = Annotated[dict, Depends(current_session_user)]
User = Annotated[dict, Depends(current_user)]


def require_admin(user: User):
    if not user["is_admin"]:
        raise HTTPException(403, "Administrator access required.")


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=256)
    remember: bool = False

    @field_validator("email")
    @classmethod
    def validate_email(cls, value):
        value = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Invalid email address.")
        return value


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    password: str = Field(min_length=12, max_length=256)


class NewPassword(BaseModel):
    password: str = Field(min_length=12, max_length=256)


class TokenRequest(BaseModel):
    token: str = Field(min_length=16, max_length=128)


class ResetPassword(NewPassword, TokenRequest):
    pass


class ChangePassword(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)


class ForgotPassword(BaseModel):
    email: str = Field(min_length=3, max_length=254)


@router.post("/auth/register", status_code=201,
             dependencies=[Depends(rate_limit.throttle("register", 5, 3600))])
def register(req: Registration, background: BackgroundTasks):
    try:
        user = accounts.register(req.email, req.name.strip(), req.password)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Unable to register this address.")
    background.add_task(system_mailer.send_verification_email, req.email, req.name.strip(),
                        accounts.create_auth_token(user, "verify_email"))
    return {"token": accounts.issue_session(user, req.remember),
            "email_verification_required": settings.require_email_verification}


@router.post("/auth/login", dependencies=[Depends(rate_limit.throttle("login", 20, 60))])
def login(req: Credentials, request: Request):
    rate_limit.check_login_allowed(request, req.email)
    user = accounts.authenticate(req.email, req.password)
    if user is None:
        rate_limit.record_login_failure(request, req.email)
        raise HTTPException(401, "Invalid email address or password.")
    rate_limit.clear_login_failures(request, req.email)
    return {"token": accounts.issue_session(user, req.remember)}


@router.post("/auth/verify-email", dependencies=[Depends(rate_limit.throttle("verify-email", 20, 3600))])
def verify_email(req: TokenRequest):
    account_id = accounts.consume_auth_token(req.token, "verify_email")
    if account_id is None:
        raise HTTPException(400, "This confirmation link is invalid or has expired.")
    accounts.mark_email_verified(account_id)
    return {"status": "VERIFIED"}


@router.post("/auth/resend-verification", dependencies=[Depends(rate_limit.throttle("resend-verification", 5, 3600))])
def resend_verification(user: SessionUser, background: BackgroundTasks):
    if not user["email_verified"]:
        background.add_task(system_mailer.send_verification_email, user["email"], user["name"],
                            accounts.create_auth_token(user["id"], "verify_email"))
    return {"status": "SENT"}


@router.post("/auth/forgot-password", status_code=202,
             dependencies=[Depends(rate_limit.throttle("forgot-password", 5, 3600))])
def forgot_password(req: ForgotPassword, background: BackgroundTasks):
    """Always answers 202 so the response never reveals whether an address is registered."""
    email = req.email.strip().lower()
    account = accounts.account_by_email(email)
    key = f"forgot-email:{email}"
    if account and not rate_limit.limiter.blocked(key, 3, 3600):
        rate_limit.limiter.hit(key, 3600)
        background.add_task(system_mailer.send_password_reset_email, account["email"], account["name"],
                            accounts.create_auth_token(account["id"], "reset_password"))
    return {"status": "ACCEPTED"}


@router.post("/auth/reset-password", dependencies=[Depends(rate_limit.throttle("reset-password", 10, 3600))])
def reset_password(req: ResetPassword):
    account_id = accounts.consume_auth_token(req.token, "reset_password")
    if account_id is None:
        raise HTTPException(400, "This reset link is invalid or has expired.")
    accounts.set_password(account_id, req.password)  # also signs out every session
    accounts.mark_email_verified(account_id)  # the reset link proves control of the inbox
    return {"status": "PASSWORD_RESET"}


@router.post("/auth/change-password", dependencies=[Depends(rate_limit.throttle("change-password", 10, 3600))])
def change_password(req: ChangePassword, user: SessionUser, request: Request,
                    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
    key = f"change-password-fail:{user['id']}"
    if rate_limit.limiter.blocked(key, rate_limit.LOGIN_FAIL_LIMIT, rate_limit.LOGIN_FAIL_WINDOW):
        raise HTTPException(429, "Too many attempts. Please try again later.")
    if not accounts.verify_password(user["id"], req.current_password):
        rate_limit.limiter.hit(key, rate_limit.LOGIN_FAIL_WINDOW)
        raise HTTPException(400, "Current password is incorrect.")
    rate_limit.limiter.reset(key)
    accounts.set_password(user["id"], req.new_password)  # revokes every session, including this one
    return {"token": accounts.issue_session(user["id"], remember=True)}


@router.get("/auth/me")
def me(user: SessionUser):
    return {
        "email_verified": bool(user["email_verified"]),
        "email_verification_required": settings.require_email_verification,
        "is_admin": bool(user["is_admin"]),
        "id": user["id"],
        "name": user["name"],
        "email": user.get("email", ""),
        "auth_providers": accounts.user_auth_providers(user["id"]),
        "gmail_send_authorized": accounts.user_has_gmail_send(user["id"]),
    }


@router.get("/auth/providers")
def auth_providers():
    return oauth_service.oauth_providers_status()


def _oauth_callback_url(provider: str) -> str:
    return f"{settings.oauth_backend_url.rstrip('/')}/api/auth/oauth/{provider}/callback"


def _frontend_error_redirect(message: str) -> RedirectResponse:
    base = settings.oauth_frontend_url.rstrip("/")
    return RedirectResponse(url=f"{base}/#auth_error={quote(message)}", status_code=302)


def _complete_oauth_callback(
    provider: str,
    code: Optional[str],
    state: Optional[str],
    error: Optional[str],
    user_json: Optional[str] = None,
) -> RedirectResponse:
    if error:
        return _frontend_error_redirect(f"{provider.title()} sign-in failed: {error}")
    if not code or not state:
        return _frontend_error_redirect(f"{provider.title()} sign-in was cancelled or incomplete.")
    saved_state = accounts.consume_oauth_state(state, provider)
    if saved_state is None:
        return _frontend_error_redirect("Sign-in session expired. Please try again.")
    try:
        profile = oauth_service.exchange_code_and_fetch_profile(
            provider=provider,
            code=code,
            callback_url=_oauth_callback_url(provider),
            user_json=user_json,
            code_verifier=saved_state["code_verifier"],
            nonce=saved_state["nonce"],
        )
        account_id = accounts.find_or_create_oauth_account(
            provider=provider,
            provider_user_id=profile.provider_user_id,
            email=profile.email,
            name=profile.name,
            email_verified=profile.email_verified,
        )
        if provider == "google" and profile.access_token:
            accounts.save_oauth_token(
                account_id=account_id,
                provider="google",
                access_token=profile.access_token,
                refresh_token=profile.refresh_token,
                scope=profile.scope,
                expires_at=profile.expires_at,
                sender_email=profile.email,
            )
        login_code = accounts.create_login_code(account_id, remember=bool(saved_state["remember"]))
        gmail_send = "1" if accounts.user_has_gmail_send(account_id) else "0"
        base = settings.oauth_frontend_url.rstrip("/")
        return RedirectResponse(
            url=f"{base}/#oauth_code={quote(login_code)}&provider={quote(provider)}&gmail_send={gmail_send}",
            status_code=302,
        )
    except accounts.AccountLinkError as exc:
        return _frontend_error_redirect(str(exc))
    except Exception:
        logger.exception("OAuth callback failed for provider %s", provider)
        return _frontend_error_redirect(f"{provider.title()} sign-in could not be completed.")


@router.get("/auth/oauth/{provider}/start")
def oauth_start(provider: str, remember: bool = True):
    if provider not in oauth_service.SUPPORTED_PROVIDERS:
        raise HTTPException(404, "Unsupported OAuth provider.")
    status = oauth_service.oauth_providers_status()
    if not status.get(provider, {}).get("configured"):
        return _frontend_error_redirect(f"{provider.title()} sign-in is not configured on this server.")
    verifier, challenge = oauth_service.new_pkce_pair()
    nonce = oauth_service.new_nonce()
    state = accounts.create_oauth_state(provider, remember=remember, code_verifier=verifier, nonce=nonce)
    url = oauth_service.build_authorize_url(provider, state, _oauth_callback_url(provider),
                                            code_challenge=challenge, nonce=nonce)
    return RedirectResponse(url=url, status_code=302)


@router.get("/auth/oauth/{provider}/callback")
def oauth_callback_get(
    provider: str,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    if provider not in oauth_service.SUPPORTED_PROVIDERS:
        raise HTTPException(404, "Unsupported OAuth provider.")
    return _complete_oauth_callback(provider, code, state, error)


@router.post("/auth/oauth/apple/callback")
def oauth_callback_apple(
    code: Optional[str] = Form(default=None),
    state: Optional[str] = Form(default=None),
    error: Optional[str] = Form(default=None),
    user: Optional[str] = Form(default=None),
):
    return _complete_oauth_callback("apple", code, state, error, user_json=user)


class OAuthExchange(BaseModel):
    code: str = Field(min_length=16, max_length=128)


@router.post("/auth/oauth/exchange", dependencies=[Depends(rate_limit.throttle("oauth-exchange", 20, 60))])
def oauth_exchange(req: OAuthExchange):
    """Swap the one-time code from the OAuth redirect for a session token (keeps tokens out of URLs)."""
    token = accounts.redeem_login_code(req.code)
    if token is None:
        raise HTTPException(401, "Sign-in code is invalid or expired.")
    return {"token": token}


@router.post("/auth/logout")
def logout(user: SessionUser, credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]):
    accounts.revoke_session(credentials.credentials)
    return {"status": "SIGNED_OUT"}


class Notebook(BaseModel):
    id: UUID
    name: str = Field(max_length=200)
    model_config = {"extra": "allow"}

    def serialize(self):
        value = self.model_dump_json()
        if len(value.encode()) > 8 * 1024 * 1024:
            raise HTTPException(413, "Notebook state exceeds 8 MiB.")
        return value


@router.get("/workspaces")
def list_workspaces(user: User):
    return accounts.notebooks(user["id"])


@router.post("/workspaces", status_code=201)
def create_workspace(note: Notebook, user: User):
    try:
        accounts.create_notebook(user["id"], str(note.id), note.serialize())
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Workspace ID already exists.")
    return {"revision": 1}


def authorized_workspace(user: User, x_workspace_id: Annotated[UUID, Header()]):
    key = str(x_workspace_id)
    if not accounts.owns_notebook(user["id"], key):
        raise HTTPException(404, "Workspace not found.")
    return key


WorkspaceId = Annotated[str, Depends(authorized_workspace)]


@router.put("/workspace")
def save_workspace(note: Notebook, revision: int, workspace: WorkspaceId):
    if str(note.id) != workspace:
        raise HTTPException(400, "Workspace ID mismatch.")
    if not accounts.update_notebook(workspace, revision, note.serialize()):
        raise HTTPException(409, "This notebook changed in another tab. Reload before editing.")
    return {"revision": revision + 1}


@router.delete("/workspace")
def delete_workspace(workspace: WorkspaceId, revision: int):
    if not accounts.update_notebook(workspace, revision, None):
        raise HTTPException(409, "This notebook changed. Reload before deleting.")
    return {"status": "DELETED"}
