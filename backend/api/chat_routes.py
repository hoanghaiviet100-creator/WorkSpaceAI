from typing import Any, Dict
from fastapi import APIRouter, HTTPException
from backend.api.workspace import ScopedEmail, ScopedRepository
from backend.core.schemas import RouteType, UserRequest
from backend.providers.llm_provider import EmailDraftUnavailable
from backend.repositories.account_repository import notebook_state
from backend.services.qa_service import QAService
from backend.services.reconciliation_service import reconciliation_service
from backend.services.router_service import route_user_request

router = APIRouter(prefix="/api", tags=["Chat & Orchestration"])


@router.post("/chat")
def handle_user_request(req: UserRequest, email_service: ScopedEmail, repository: ScopedRepository) -> Dict[str, Any]:
    """
    POST /api/chat
    Router endpoint: Receives user request, classifies route, and delegates to corresponding service.
    """
    if email_service.workspace_id and any(key not in repository.documents for key in req.selected_doc_ids or []):
        raise HTTPException(404, "Source not found in this workspace.")
    route, missing_slots = route_user_request(req)

    if route == RouteType.REJECTED_SAFEGUARD:
        return {
            "route": route,
            "status": "BLOCKED_BY_SAFEGUARD",
            "message": "Request blocked by R7 Prompt-Injection / Security Safeguard.",
            "details": missing_slots,
        }

    if route == RouteType.CLARIFICATION_FLOW:
        return {
            "route": route,
            "status": "AWAITING_CLARIFICATION",
            "message": f"Please clarify the following missing information before proceeding: {', '.join(missing_slots)}",
            "missing_slots": missing_slots,
        }

    if route == RouteType.QA_FLOW:
        return QAService(repository=repository).answer_question(
            query=req.query,
            selected_doc_ids=req.selected_doc_ids,
            conversation_history=req.conversation_history,
        )

    if route == RouteType.RECONCILE_FLOW:
        if email_service.workspace_id:
            try:
                return reconciliation_service.reconcile_notebook(notebook_state(email_service.workspace_id), req.reference_date)
            except (KeyError, ValueError, TypeError) as exc:
                raise HTTPException(422, "Check the task fields and deadlines in this notebook.") from exc
        return reconciliation_service.reconcile(reference_date=req.reference_date)

    if route == RouteType.EMAIL_FLOW:
        try:
            return email_service.create_draft(req)
        except EmailDraftUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "route": route,
        "status": "UNKNOWN_ROUTE",
        "message": "No matching handler found for request.",
    }


# Alias for backward-compatibility and clean route API
handle_chat = handle_user_request
