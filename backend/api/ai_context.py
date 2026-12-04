"""Binds the signed-in user's AI preference and billing account to the current request."""
from typing import Annotated, Optional

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials

from backend.api.identity import bearer
from backend.repositories import account_repository as accounts
from backend.core.quota_context import current_account, current_provider
from backend.providers.llm_provider import llm_provider

VALID_PROVIDERS = ("ollama", "gemini")


def effective_provider(user: dict) -> str | None:
    """The user's chosen provider, or None to follow the server default."""
    choice = user.get("preferred_provider") or ""
    if choice == "gemini" and not llm_provider.is_gemini_configured():
        return None
    return choice if choice in VALID_PROVIDERS else None


# async on purpose: the ContextVars must be set in the request task so the threadpool
# that runs the sync endpoint inherits them.
async def bind_ai_context(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(bearer)] = None,
) -> None:
    """Never rejects: public routes (e.g. health) stay public and protected routes authenticate themselves."""
    row = accounts.session_user(credentials.credentials) if credentials else None
    if row is None:
        return
    user = dict(row)
    current_account.set(user["id"])
    current_provider.set(effective_provider(user))
