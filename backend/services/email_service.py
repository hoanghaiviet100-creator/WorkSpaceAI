# backend/services/email_service.py
# CSC10014 Feature 3: Context-Aware Email Reporting Service.
# Encapsulates draft creation, cryptographic snapshot approval, and controlled SMTP dispatch.
# Guarantees NFR-04: tamper-proof SHA‑256, duplicate‑send prevention, single dispatch per approved digest, no auto‑retry on DELIVERY_UNKNOWN.

from __future__ import annotations

from datetime import datetime, timezone
from email.mime.base import MIMEBase
from email import encoders
import hashlib
import mimetypes
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import re
import smtplib
from typing import Any, Dict, List, Optional, Union
import uuid
from uuid import UUID

from backend.algorithms.email_state_machine import (
    APPROVED,
    DRAFT,
    FAILED,
    SENT,
    FSMStateError,
    SecurityError,
    _normalize_recipients,
    approve_snapshot,
    prepare_draft_for_approval,
    validate_rfc5322_email,
    verify_and_lock_for_send,
)
from backend.core.config import settings
from backend.core.schemas import (
    AttachmentSnapshot,
    EmailDraftPayload,
    EmailDraftRecord,
    EmailFSMState,
    EmailState,
    RouteType,
    UserRequest,
)
from backend.providers.llm_provider import LLMProvider, llm_provider
from backend.repositories import account_repository as accounts
from backend.repositories.draft_repository import DraftRepository, draft_repository
from backend.repositories.workspace_repository import WorkspaceRepository, workspace_repository
from backend.services.document_service import UPLOAD_CACHE_DIR
from backend.services import oauth_service


def _load_attachments(
    attachments: List[str], repository: WorkspaceRepository, msg: Optional[MIMEMultipart] = None, read_original=None
) -> list[AttachmentSnapshot]:
    """Fingerprint the same bytes and metadata that will be used for each MIME part."""
    if len(attachments) > 20:
        raise ValueError("At most 20 attachments can be sent.")
    manifest = []
    remaining = 25 * 1024 * 1024
    cache_dir = UPLOAD_CACHE_DIR.resolve()
    for doc_id in attachments:
        metadata = repository.documents.get(doc_id)
        if metadata is None or not re.fullmatch(r"[^/\\:\x00-\x1f]+", doc_id) or doc_id in (".", ".."):
            raise ValueError("Tệp đính kèm không thuộc thư viện tài liệu.")
        if read_original is not None:
            content = read_original(doc_id, remaining + 1)
        else:
            path = cache_dir / doc_id
            if path.resolve().parent != cache_dir or path.is_symlink() or not path.is_file():
                raise ValueError("Không tìm thấy bản gốc của tệp đính kèm. Vui lòng tải lại.")
            with path.open("rb") as stream:
                content = stream.read(remaining + 1)
        if len(content) > remaining:
            raise ValueError("Tổng dung lượng tệp đính kèm vượt quá 25 MiB.")
        remaining -= len(content)
        item = AttachmentSnapshot(doc_id=doc_id, version_id=metadata.version_id,
                                  doc_name=metadata.doc_name, file_hash=hashlib.sha256(content).hexdigest())
        if item.file_hash != metadata.file_hash:
            raise ValueError("Nội dung tệp đã thay đổi. Vui lòng tải lại bản gốc.")
        manifest.append(item)
        if msg is None:
            continue
        mime_type, _ = mimetypes.guess_type(item.doc_name)
        main_type, sub_type = (mime_type or "application/octet-stream").split("/", 1)
        part = MIMEBase(main_type, sub_type)
        part.set_payload(content)
        encoders.encode_base64(part)
        part.add_header("Content-Disposition", "attachment", filename=item.doc_name)
        msg.attach(part)
    return manifest


class DeliveryModeChanged(ValueError):
    pass


def delivery_mode() -> str:
    return "gmail_real" if settings.email_dispatch_mode == "gmail_real" else "local_mock"


class EmailService:
    """Nghiệp vụ nháp email & máy trạng thái duyệt gửi (Context-Aware Email Service)."""

    def __init__(
        self,
        draft_repo: Optional[DraftRepository] = None,
        workspace_repo: Optional[WorkspaceRepository] = None,
        provider: Optional[LLMProvider] = None,
        read_original=None, workspace_id: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> None:
        self.read_original = read_original
        self.workspace_id = workspace_id
        self.user_id = user_id
        self.draft_repo = draft_repo or draft_repository
        self.workspace_repo = workspace_repo or workspace_repository
        self.provider = provider or llm_provider

    def effective_delivery_mode(self) -> str:
        if self.user_id and accounts.user_has_gmail_send(self.user_id):
            return "gmail_oauth"
        return delivery_mode()

    def create_draft(
        self,
        workspace_id: Optional[Union[UserRequest, UUID, str]] = None,
        recipients: Optional[Union[List[str], str]] = None,
        subject: Optional[str] = None,
        body: Optional[str] = None,
        citations: Optional[List[str]] = None,
        attachments: Optional[List[str]] = None,
        req: Optional[UserRequest] = None,
    ) -> Union[EmailDraftRecord, Dict[str, Any]]:
        """
        Creates an email draft in DRAFT state.
        Supports both:
        1. Context-aware generation from UserRequest (backward compatibility for /api/chat).
        2. Direct manual composition with (workspace_id, recipients, subject, body, citations, attachments).
        """
        user_req = workspace_id if isinstance(workspace_id, UserRequest) else req
        if user_req is not None:
            recipient = user_req.recipient_email
            if not recipient:
                extracted = re.findall(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", user_req.query)
                if not extracted:
                    return {
                        "route": RouteType.CLARIFICATION_FLOW,
                        "status": "AWAITING_CLARIFICATION",
                        "message": "Vui lòng bổ sung địa chỉ email của người nhận.",
                        "missing_slots": ["recipient_email"],
                    }
                recipient = extracted[0]

            retrieved = self.workspace_repo.search(
                user_req.query, top_k=2, selected_doc_ids=user_req.selected_doc_ids
            )
            found_citations = [f"{c.doc_name} (Page {c.page_number})" for c in retrieved]

            gen_subject, gen_body = self.provider.generate_email_draft(
                query=user_req.query,
                chunks=retrieved,
                recipient_email=recipient,
            )

            draft_payload = EmailDraftPayload(
                draft_id=str(uuid.uuid4()),
                recipient_email=recipient,
                subject=gen_subject,
                body=gen_body,
                citations=found_citations,
            )
            staged = prepare_draft_for_approval(draft_payload)
            self.draft_repo.save(staged)
            return {
                "route": RouteType.EMAIL_FLOW,
                "status": "PENDING_APPROVAL",
                "draft": staged,
            }

        # Feature 3 Direct Specification: (workspace_id, recipients, subject, body, citations)
        if self.workspace_id is not None:
            if workspace_id is not None and str(workspace_id) != self.workspace_id:
                raise ValueError("Workspace ID mismatch.")
            workspace_id = self.workspace_id
        if isinstance(workspace_id, str):
            try:
                ws_uuid = UUID(workspace_id)
            except ValueError:
                # Deterministic uuid from name or fallback
                ws_uuid = uuid.uuid5(uuid.NAMESPACE_DNS, workspace_id)
        elif isinstance(workspace_id, UUID):
            ws_uuid = workspace_id
        else:
            ws_uuid = uuid.uuid4()

        if not subject or not subject.strip():
            raise ValueError("Email subject cannot be empty.")

        norm_recipients = _normalize_recipients(recipients)
        for r in norm_recipients.split(",") if norm_recipients else ():
            if not validate_rfc5322_email(r):
                raise ValueError(f"Invalid RFC-5322 recipient email address: '{r}'")

        if self.workspace_id and any(key not in self.workspace_repo.documents for key in attachments or []):
            raise ValueError("Attachment not found in this workspace.")
        new_draft = EmailDraftRecord(
            id=uuid.uuid4(),
            workspace_id=ws_uuid,
            recipients=recipients or norm_recipients,
            subject=subject,
            body=body or "",
            fsm_state=EmailFSMState.DRAFT,
            sha256_digest=None,
            audit_timestamp=datetime.now(timezone.utc),
            citations=citations or [],
            attachments=attachments or [],
        )
        self.draft_repo.save(new_draft)
        return new_draft

    def approve_draft_snapshot(
        self,
        draft_id: Union[UUID, str],
        recipients: Optional[Union[List[str], str]] = None,
        subject: Optional[str] = None,
        body: Optional[str] = None,
        attachments: Optional[List[str]] = None,
        user_confirmed: bool = False,
        revision: Optional[int] = None,
        attachment_snapshot: Optional[list[AttachmentSnapshot]] = None,
        expected_mode: Optional[str] = None,
    ) -> EmailDraftRecord | EmailDraftPayload:
        """
        # UC-08: Review and Approve Email Snapshot.
        Validates payload, enforces explicit human confirmation, transitions to APPROVED,
        computes and binds the canonical SHA-256 digest, and updates audit timestamp.
        """
        stored = self.draft_repo.get(draft_id)
        if stored is None:
            raise KeyError(f"Draft with ID '{draft_id}' not found.")

        current_state = stored.fsm_state or stored.state
        if current_state not in (DRAFT, EmailState.PENDING_APPROVAL, FAILED, APPROVED):
            raise FSMStateError(f"Cannot approve a draft in state {current_state}.")
        if (revision is not None and revision != stored.revision) or (current_state == APPROVED and revision is None):
            raise FSMStateError("This draft changed. Review its current version again.")
        if not user_confirmed:
            raise PermissionError("Explicit approval is required.")

        # Fall back to existing draft content if not overridden
        final_recipients = (
            recipients
            if recipients is not None
            else (getattr(stored, "recipients", None) or getattr(stored, "recipient_email", ""))
        )
        final_subject = subject if subject is not None else getattr(stored, "subject", "")
        final_body = body if body is not None else getattr(stored, "body", "")

        ids = attachments if attachments is not None else stored.attachments
        if attachments is None and isinstance(stored, EmailDraftPayload):
            ids = ids or stored.attachment_ids
        manifest = _load_attachments(ids, self.workspace_repo, read_original=self.read_original)
        if attachment_snapshot is not None and attachment_snapshot != manifest:
            raise SecurityError("Attachments changed. Review the current files again.")
        mode = self.effective_delivery_mode()
        _, digest = approve_snapshot(
            dispatch_mode=mode,
            recipients=final_recipients,
            subject=final_subject,
            body=final_body,
            user_confirmed=user_confirmed,
            attachments=[item.model_dump() for item in manifest],
        )
        if expected_mode is not None and expected_mode != mode:
            raise DeliveryModeChanged("Email delivery mode changed. Review the draft again.")
        stored.dispatch_mode = mode
        stored.attachment_snapshot = manifest

        stored.subject = final_subject
        stored.body = final_body
        stored.attachments = ids
        if isinstance(stored, EmailDraftPayload):
            stored.recipient_email = _normalize_recipients(final_recipients)
            stored.attachment_ids = ids
            stored.payload_hash = digest
        else:
            stored.recipients = final_recipients
            stored.sha256_digest = digest
        self._set_draft_state(stored, EmailFSMState.APPROVED)
        self.draft_repo.save(stored)
        return stored

    def _set_draft_state(self, stored: Any, fsm_state: EmailFSMState) -> str:
        """Safely updates state and audit timestamp across EmailDraftRecord and EmailDraftPayload."""
        now_ts = datetime.now(timezone.utc)
        if hasattr(stored, "fsm_state"):
            stored.fsm_state = fsm_state
        if hasattr(stored, "state"):
            if fsm_state == EmailFSMState.SENT:
                stored.state = EmailState.SENT
            elif fsm_state == EmailFSMState.APPROVED:
                stored.state = EmailState.APPROVED
            elif fsm_state in (EmailFSMState.FAILED, EmailFSMState.DELIVERY_UNKNOWN):
                stored.state = EmailState.FAILED_RETRYABLE
            else:
                stored.state = EmailState.PENDING_APPROVAL
        if hasattr(stored, "audit_timestamp"):
            stored.audit_timestamp = now_ts
        return now_ts.isoformat()

    def dispatch_email(
        self, draft_id: Union[UUID, str], reviewed_digest: Optional[str] = None,
        expected_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        # UC-09: Send Email and Track Outcome.
        Pre-dispatch gate:
        - Checks FSM state == APPROVED
        - Blocks duplicate dispatch (state == SENT)
        - Verifies SHA-256 integrity digest against current payload

        Dispatches via mock mode or authenticated Gmail SMTP STARTTLS (port 587).
        Persists outcome to FSM:
        - SENT: accepted by relay
        - FAILED: SMTPAuthenticationError or general error
        - DELIVERY_UNKNOWN: timeout/disconnect (no auto-retry)
        """
        stored = self.draft_repo.get(draft_id)
        if stored is None:
            raise KeyError(f"Draft with ID '{draft_id}' not found.")

        current_state = getattr(stored, "fsm_state", None) or getattr(stored, "state", "")
        expected_digest = getattr(stored, "sha256_digest", None) or getattr(stored, "payload_hash", "")
        recipients = getattr(stored, "recipients", None) or getattr(stored, "recipient_email", "")
        subject = getattr(stored, "subject", "")
        body = getattr(stored, "body", "")
        attachments = getattr(stored, "attachments", None) or getattr(stored, "attachment_ids", []) or []

        mode = self.effective_delivery_mode()
        if current_state == SENT:
            raise FSMStateError("Duplicate dispatch blocked: email draft has already been sent.")
        if current_state != APPROVED:
            raise FSMStateError(f"Draft must be APPROVED to send (state: {current_state}).")
        if stored.dispatch_mode != mode or (expected_mode is not None and mode != expected_mode):
            raise DeliveryModeChanged("Email delivery mode changed. Review the draft again.")
        if reviewed_digest is not None and reviewed_digest != expected_digest:
            raise SecurityError("The approved version changed. Review it again.")

        msg = MIMEMultipart()
        try:
            manifest = _load_attachments(attachments, self.workspace_repo, msg, self.read_original)
            verify_and_lock_for_send(current_state, expected_digest, recipients, subject, body,
                                     [item.model_dump() for item in manifest], mode)
            if manifest != stored.attachment_snapshot:
                raise SecurityError("The approved attachments changed. Review them again.")
        except (SecurityError, ValueError, OSError):
            self._set_draft_state(stored, EmailFSMState.DRAFT)
            self.draft_repo.save(stored)
            raise

        # Commit the revision-checked claim before SMTP. A worker crash leaves this draft locked.
        self._set_draft_state(stored, EmailFSMState.SENDING)
        self.draft_repo.save(stored)
        outcome, error = EmailFSMState.SENT, None
        oauth_sender = ""
        if mode == "gmail_oauth":
            token_info = oauth_service.refresh_google_access_token(self.user_id or "")
            if token_info is None:
                outcome, error = (
                    EmailFSMState.FAILED,
                    "Google Gmail send permission is missing or expired. Please sign in with Google again.",
                )
            else:
                access_token, oauth_sender = token_info
                outcome, error = oauth_service.send_via_gmail_api(
                    access_token,
                    oauth_sender,
                    msg,
                    _normalize_recipients(recipients).split(","),
                    subject,
                    body,
                )
        elif mode == "gmail_real":
            outcome, error = self._send_smtp(msg, _normalize_recipients(recipients).split(","), subject, body)
        timestamp = self._set_draft_state(stored, outcome)
        self.draft_repo.save(stored)
        result = {
            "status": outcome.value, "fsm_state": outcome.value, "draft_id": str(draft_id),
            "dispatch_mode": mode, "sha256_digest": expected_digest, "audit_timestamp": timestamp,
        }
        if error:
            result["error"] = error
        else:
            if mode == "local_mock":
                result["message"] = "Mock send completed."
            elif mode == "gmail_oauth":
                result["message"] = "Gmail API accepted the message."
                result.update(sender=oauth_sender, recipient=recipients, attachments=attachments)
            else:
                result["message"] = "SMTP accepted the message."
                result.update(sender=settings.gmail_sender_email, recipient=recipients, attachments=attachments)
        return result

    @staticmethod
    def _send_smtp(msg: MIMEMultipart, recipients: list[str], subject: str, body: str):
        sender = settings.gmail_sender_email.strip()
        password = settings.gmail_app_password.strip().replace(" ", "")
        if not sender or not password:
            return EmailFSMState.FAILED, "Gmail sender email or app password is not configured."
        handing_off = False
        accepted = False
        try:
            msg["From"], msg["To"], msg["Subject"] = sender, ", ".join(recipients), subject
            msg.attach(MIMEText(body, "plain", "utf-8"))
            message = msg.as_string()
            port = int(settings.smtp_port or 587)
            transport = smtplib.SMTP_SSL if port == 465 else smtplib.SMTP
            with transport(settings.smtp_host or "smtp.gmail.com", port, timeout=90) as server:
                if port != 465:
                    server.ehlo()
                    server.starttls()
                    server.ehlo()
                server.login(sender, password)
                handing_off = True
                refused = server.sendmail(sender, recipients, message)
                if refused:
                    return EmailFSMState.DELIVERY_UNKNOWN, "SMTP accepted only some recipients. Check delivery."
                accepted = True
        except Exception as exc:
            # QUIT can fail after the relay has already accepted DATA.
            if accepted:
                return EmailFSMState.SENT, None
            if isinstance(exc, smtplib.SMTPAuthenticationError):
                return EmailFSMState.FAILED, f"SMTP Authentication Error: {exc}"
            if handing_off and not isinstance(exc, (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused)):
                return EmailFSMState.DELIVERY_UNKNOWN, "DELIVERY_UNKNOWN: SMTP handoff was not confirmed."
            return EmailFSMState.FAILED, f"SMTP delivery failure: {exc}"
        return EmailFSMState.SENT, None

    def approve_and_send(
        self,
        draft_id: str,
        recipient_email: str,
        subject: str,
        body: str,
        attachments: Optional[List[str]] = None,
        user_confirmed: bool = False,
    ) -> Dict[str, Any]:
        """
        Backward-compatibility convenience method:
        Approves draft snapshot and dispatches in one coordinated invocation.
        """
        approved = self.approve_draft_snapshot(
            draft_id=draft_id,
            recipients=recipient_email,
            subject=subject,
            body=body,
            attachments=attachments,
            user_confirmed=user_confirmed,
        )
        return self.dispatch_email(draft_id, getattr(approved, "sha256_digest", None) or approved.payload_hash)


# Singleton instance
email_service = EmailService()


def handle_email_draft_request(req: UserRequest) -> Dict[str, Any]:
    return email_service.create_draft(req)


def handle_email_approve_request(
    draft_id: str,
    recipient_email: str,
    subject: str,
    body: str,
    user_confirmed: bool = False,
) -> Dict[str, Any]:
    return email_service.approve_and_send(
        draft_id=draft_id,
        recipient_email=recipient_email,
        subject=subject,
        body=body,
        user_confirmed=user_confirmed,
    )
