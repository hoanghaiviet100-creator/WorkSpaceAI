from contextlib import asynccontextmanager
import logging
from pathlib import Path
import sqlite3
import sys

# Ensure project root directory is in sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from backend.api.ai_context import bind_ai_context
from backend.api.request_limits import RequestSizeLimit
from backend.services.quota_service import QuotaExceeded
from backend.api.identity import router as identity_router
from backend.api.chat_routes import handle_user_request, router as chat_router
from backend.api.document_routes import router as document_router
from backend.api.email_routes import approve_email, router as email_router
from backend.api.f2_study_routes import router as study_router
from backend.api.runtime_routes import router as runtime_router
from backend.core.config import settings, validate_production_settings
from backend.repositories.account_repository import catalog
from backend.repositories.workspace_repository import workspace_repository
from backend.services.f2_study_job_service import reconcile_study_jobs

logger = logging.getLogger(__name__)

validate_production_settings()


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    if settings.redis_url and settings.redis_url.strip():
        try:
            summary = reconcile_study_jobs()
            logger.info("API startup study job reconcile summary: %s", summary)
        except Exception as exc:  # pragma: no cover - defensive startup fallback
            logger.warning("API startup study job reconcile skipped: %s", exc)
    yield


app = FastAPI(
    title="WorkspaceAI — CSC10014 Virtual Assistant Backend",
    lifespan=_lifespan,
)

app.add_middleware(RequestSizeLimit)

# Include API Routers
app.include_router(identity_router)
ai_scope = [Depends(bind_ai_context)]
app.include_router(chat_router, dependencies=ai_scope)
app.include_router(email_router, dependencies=ai_scope)
app.include_router(document_router, dependencies=ai_scope)
app.include_router(runtime_router)
app.include_router(study_router, dependencies=ai_scope)


@app.exception_handler(QuotaExceeded)
def quota_exceeded_handler(_request, exc: QuotaExceeded):
    return JSONResponse(
        {"detail": exc.message, "code": "QUOTA_EXCEEDED", "kind": exc.kind, "retry_after": exc.retry_after},
        status_code=429,
        headers={"Retry-After": str(max(1, exc.retry_after))},
    )


@app.get("/api/health", include_in_schema=False)
def storage_readiness() -> dict[str, str]:
    """Check the workspace catalog independently of the selected AI provider."""
    try:
        with catalog() as db:
            db.execute("SELECT id FROM owned_workspaces LIMIT 1").fetchone()
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        raise HTTPException(503, "Workspace storage is unavailable.") from exc
    return {"status": "ready"}


def seed_demo_workspace() -> None:
    """Manual trigger to seed demo workspace data."""
    workspace_repository.seed_demo_workspace()


# Backward-compatible symbols for frontend or test scripts importing directly from backend.main
__all__ = [
    "app",
    "seed_demo_workspace",
    "handle_user_request",
    "approve_email",
]
