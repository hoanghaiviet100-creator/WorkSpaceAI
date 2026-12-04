"""
backend/api/email_routes.py
FastAPI router for Feature 3: Context-Aware Email Reporting & FSM Send Gate.

Endpoints:
- POST /api/email/draft: Creates draft (DRAFT state)
- POST /api/email/{draft_id}/approve: Approves snapshot, computes SHA-256 (APPROVED state)
- POST /api/email/{draft_id}/send: Dispatches email via mock/SMTP (SENT/FAILED/DELIVERY_UNKNOWN)
- GET  /api/email/audit-log: Queries transmission audit trail (PII-redacted, filterable by workspace_id)
- POST /api/email/approve/{draft_id}: Legacy combined approve & send endpoint
"""
from __future__ import annotations

import smtplib
import socket
from typing import Annotated, Any, Dict, List, Optional, Union
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from backend.algorithms.email_state_machine import FSMStateError, SecurityError
from backend.api.identity import bearer
from backend.api.workspace import ScopedEmail
from backend.core.config import settings
from backend.core.guardrails import detect_prompt_injection
from backend.core.schemas import ApproveDraftRequest, CreateDraftRequest, EmailDraftPayload, EmailDraftRecord
from backend.providers.llm_provider import EmailDraftUnavailable
from backend.repositories import account_repository as accounts
from backend.services.email_service import DeliveryModeChanged, delivery_mode

class GenerateEmailRequest(BaseModel):
    prompt: str

router = APIRouter(prefix="/api/email", tags=["Email Reporting & FSM Send Gate"])

@router.post("/generate")
def generate_email_endpoint(email_service: ScopedEmail, prompt: Optional[str] = None, req: Optional[GenerateEmailRequest] = None):
    """Generate an email subject and body from a free-form user prompt.
    Creates a real draft record in the FSM repo so it can be approved and sent.
    Accepts prompt via query param or JSON body {prompt: ...}."""
    effective_prompt = (req.prompt if req else None) or prompt or ""
    if not effective_prompt.strip():
        raise HTTPException(status_code=400, detail="prompt is required")
    if detect_prompt_injection(effective_prompt)[0]:
        raise HTTPException(status_code=400, detail="Request blocked by the prompt-injection safeguard.")
    try:
        subject, body = email_service.provider.generate_email_draft(effective_prompt, [])
        draft = email_service.create_draft(subject=subject, body=body, recipients="")
        return {"subject": draft.subject, "body": draft.body, "draft_id": str(draft.id)}
    except EmailDraftUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/connection")
def get_email_connection(
    credentials: Annotated[Optional[HTTPAuthorizationCredentials], Depends(bearer)] = None,
):
    """Returns whether Gmail OAuth, Gmail SMTP, or local mock mode is active."""
    user = accounts.session_user(credentials.credentials) if credentials else None
    gmail_oauth_authorized = bool(user and accounts.user_has_gmail_send(user["id"]))
    mock = settings.email_dispatch_mode != "gmail_real"
    configured = bool(settings.gmail_sender_email.strip() and settings.gmail_app_password.strip())
    return {
        "mode": "gmail_oauth" if gmail_oauth_authorized else ("local_mock" if mock else "gmail_real"),
        "configured": configured or gmail_oauth_authorized,
        "gmail_oauth_authorized": gmail_oauth_authorized,
    }


@router.post("/draft", response_model=Union[EmailDraftRecord, Dict[str, Any]])
def create_draft_endpoint(email_service: ScopedEmail, req: CreateDraftRequest) -> Union[EmailDraftRecord, Dict[str, Any]]:
    """
    POST /api/email/draft
    Creates a new email draft in DRAFT state. Validates recipient format per RFC-5322.
    """
    try:
        return email_service.create_draft(
            workspace_id=req.workspace_id,
            recipients=req.recipients,
            subject=req.subject,
            body=req.body,
            citations=req.citations,
            attachments=req.attachments,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/{draft_id}/status")
def draft_status(email_service: ScopedEmail, draft_id: str):
    draft = email_service.draft_repo.get(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found.")
    return {"revision": draft.revision, "state": draft.fsm_state or draft.state,
            "dispatch_mode": draft.dispatch_mode, "current_mode": email_service.effective_delivery_mode()}


@router.post("/{draft_id}/approve", response_model=Union[EmailDraftRecord, EmailDraftPayload])
def approve_snapshot_endpoint(
    email_service: ScopedEmail,
    draft_id: str,
    req: Optional[ApproveDraftRequest] = None,
    recipients: Optional[str] = None,
    subject: Optional[str] = None,
    body: Optional[str] = None,
    user_confirmed: bool = False,
) -> Union[EmailDraftRecord, EmailDraftPayload]:
    """
    POST /api/email/{draft_id}/approve
    UC-08: Review and Approve Email Snapshot.
    Locks in canonical SHA-256 digest and transitions draft state to APPROVED.
    """
    try:
        target_recipients = (req.recipients if req and req.recipients is not None else recipients)
        target_subject = (req.subject if req and req.subject is not None else subject)
        target_body = (req.body if req and req.body is not None else body)
        target_attachments = (req.attachments if req and req.attachments is not None else None)
        target_confirmed = (req.user_confirmed if req is not None else user_confirmed)

        return email_service.approve_draft_snapshot(
            draft_id=draft_id,
            recipients=target_recipients,
            subject=target_subject,
            body=target_body,
            attachments=target_attachments,
            user_confirmed=target_confirmed,
            revision=req.revision if req else None,
            expected_mode=req.expected_mode if req else None,
            attachment_snapshot=req.attachment_snapshot if req else None,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except DeliveryModeChanged as exc:
        raise HTTPException(status_code=412, detail=str(exc))
    except (FSMStateError, SecurityError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/{draft_id}/send", response_model=Dict[str, Any])
def send_email_endpoint(email_service: ScopedEmail, draft_id: str, reviewed_digest: str) -> Dict[str, Any]:
    """
    POST /api/email/{draft_id}/send
    UC-09: Send Email and Track Outcome.
    Enforces that state is APPROVED and SHA-256 digest matches. Prevents duplicate sends.
    Transmits via SMTP and records SENT, FAILED, or DELIVERY_UNKNOWN.
    """
    try:
        return email_service.dispatch_email(draft_id, reviewed_digest)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except DeliveryModeChanged as exc:
        raise HTTPException(status_code=412, detail=str(exc))
    except (FSMStateError, SecurityError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPException, socket.timeout, TimeoutError, OSError, RuntimeError) as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/audit-log", response_model=List[Dict[str, Any]])
def get_audit_log_endpoint(email_service: ScopedEmail, workspace_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    GET /api/email/audit-log?workspace_id=...
    Retrieves transmission audit trail with snapshot hashes, timestamps, and delivery states.
    PII-protected: Excludes plaintext recipient email addresses and body content.
    """
    if email_service.workspace_id is not None:
        if workspace_id and workspace_id != email_service.workspace_id:
            raise HTTPException(404, "Workspace not found.")
        records = email_service.draft_repo.list_all()
    elif workspace_id:
        records = email_service.draft_repo.list_by_workspace(workspace_id)
    else:
        records = email_service.draft_repo.list_all()

    sanitized: List[Dict[str, Any]] = []
    for r in records:
        entry = {
            "id": getattr(r, "id", None) or getattr(r, "draft_id", ""),
            "draft_id": str(getattr(r, "id", None) or getattr(r, "draft_id", "")),
            "workspace_id": email_service.workspace_id or getattr(r, "workspace_id", None),
            "fsm_state": getattr(r, "fsm_state", None) or getattr(r, "state", ""),
            "state": getattr(r, "fsm_state", None) or getattr(r, "state", ""),
            "sha256_digest": getattr(r, "sha256_digest", None) or getattr(r, "payload_hash", None),
            "dispatch_mode": r.dispatch_mode,
            "audit_timestamp": getattr(r, "audit_timestamp", None),
        }
        sanitized.append(entry)
    return sanitized


@router.post("/approve/{draft_id}", response_model=Dict[str, Any])
def approve_email(
    email_service: ScopedEmail,
    draft_id: str,
    recipient_email: str,
    subject: str,
    body: str,
    attachments: Optional[List[str]] = Query(default=None),
    user_confirmed: bool = False,
) -> Dict[str, Any]:
    """
    Legacy POST /api/email/approve/{draft_id}
    Maintained for backward compatibility: coordinates snapshot approval and dispatch.
    """
    try:
        return email_service.approve_and_send(
            draft_id=draft_id,
            recipient_email=recipient_email,
            subject=subject,
            body=body,
            attachments=attachments,
            user_confirmed=user_confirmed,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except (PermissionError, ValueError, RuntimeError, SecurityError, FSMStateError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/studio/{draft_id}/send")
def send_studio_draft(email_service: ScopedEmail, draft_id: str, reviewed_digest: str, expected_mode: Optional[str] = None):
    """Studio uses the same reviewed digest and dispatch claim as the main editor."""
    try:
        return email_service.dispatch_email(draft_id, reviewed_digest, expected_mode)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except DeliveryModeChanged as exc:
        raise HTTPException(status_code=412, detail=str(exc))
    except FSMStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except (PermissionError, ValueError, SecurityError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


# Export alias
approve_email_send = approve_email
