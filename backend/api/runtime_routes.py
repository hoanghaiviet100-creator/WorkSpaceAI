from typing import Annotated, Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from backend.api.identity import User, bearer, require_admin
from backend.repositories import account_repository as accounts
from backend.services import quota_service
from backend.core.schemas import GeminiConfigRequest, ProviderSelectRequest
from backend.services.runtime_service import runtime_service

router = APIRouter(prefix="/api/runtime", tags=["Runtime Management"])


@router.get("", response_model=Dict[str, Any])
@router.get("/", response_model=Dict[str, Any], include_in_schema=False)
def get_runtime_status(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(bearer)] = None,
) -> Dict[str, Any]:
    """GET /api/runtime: AI runtime status. With a valid session it reflects that user's own model and quota."""
    row = accounts.session_user(credentials.credentials) if credentials else None
    return runtime_service.get_status(dict(row) if row else None)


class PreferenceRequest(BaseModel):
    provider: str


@router.put("/preference", response_model=Dict[str, Any])
def set_preference(req: PreferenceRequest, user: User) -> Dict[str, Any]:
    """PUT /api/runtime/preference: each signed-in user picks their own model ('ollama', 'gemini' or 'default')."""
    try:
        return runtime_service.set_preference(user, req.provider)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except PermissionError as exc:
        raise HTTPException(409, str(exc))


@router.get("/quota", response_model=Dict[str, Any])
def get_quota(user: User) -> Dict[str, Any]:
    """GET /api/runtime/quota: the caller's Gemini allowance for today."""
    return quota_service.status(user["id"])


@router.post("/provider", dependencies=[Depends(require_admin)], response_model=Dict[str, Any])
def select_provider(req: ProviderSelectRequest) -> Dict[str, Any]:
    """POST /api/runtime/provider: Switches between Ollama and Gemini runtime providers."""
    return runtime_service.select_provider(req.provider)


@router.post("/gemini", dependencies=[Depends(require_admin)], response_model=Dict[str, Any])
def configure_gemini(req: GeminiConfigRequest) -> Dict[str, Any]:
    """POST /api/runtime/gemini: Configures Gemini API key; rejects with 409 in offline-only mode."""
    try:
        return runtime_service.configure_gemini(req.api_key)
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
