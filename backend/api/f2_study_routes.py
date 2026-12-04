"""F2 Study API Router (Q02 -> Q06): Auth-Scoped, Workspace-Isolated & SQLite-Persisted."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.api.identity import User, WorkspaceId
from backend.api.workspace import ScopedRepository
from backend.core.config import settings
from backend.services import quota_service
from backend.core.f2_practice_schemas import (
    FlashcardBackView,
    FlashcardFrontView,
    QuizAnswer,
    QuizSubmission,
)
from backend.core.f2_study_schemas import (
    FlashcardDeck,
    QuizSet,
    SourceRef,
    StudyFormat,
    StudySourceSelection,
)
from backend.providers.f2_flashcard_provider import DeterministicFlashcardProvider
from backend.providers.f2_gemini_provider import GeminiStudyProvider
from backend.providers.f2_quiz_provider import DeterministicQuizProvider
from backend.providers.f2_source_content_provider import SourceContentProvider
from backend.providers.f2_study_provider import OllamaStudyProvider, StudyProviderError
from backend.providers.llm_provider import llm_provider
from backend.providers.study_queue import (
    StudyQueueProtocol,
    StudyQueueUnavailableError,
    get_default_study_queue,
)
from backend.repositories.account_repository import workspace_directory
from backend.repositories.f2_practice_repository import (
    FlashcardPracticeSession,
    InMemoryPracticeRepository,
    QuizPracticeSession,
)
from backend.repositories.study_repository import (
    InMemoryStudyRepository,
    SQLiteStudyRepository,
    StudyJobConflictError,
    StudyJobData,
    StudySessionData,
    StudySetData,
    StudyStoreProtocol,
)
from backend.repositories.workspace_repository import WorkspaceRepository
from backend.services.f2_flashcard_service import (
    F2FlashcardService,
    FlashcardGenerationError,
)
from backend.services.f2_practice_service import (
    F2PracticeService,
    PracticeAccessContext,
    PracticeError,
)
from backend.services.f2_quiz_service import F2QuizService, QuizGenerationError
from backend.services.f2_source_service import (
    F2SourceService,
    SourceAccessContext,
    SourcePreparationError,
)
from backend.services.f2_study_draft_service import (
    F2StudyDraftService,
    StudyDraftError,
)
from backend.services.f2_study_job_service import (
    build_default_study_provider,
    canonical_request_payload_hash,
    generate_and_validate_study_set,
    make_new_study_job,
    snapshot_digest,
)
from backend.services.f2_study_validation_service import (
    F2StudyValidationService,
    StudyValidationResult,
)

logger = logging.getLogger(__name__)

# Re-export for clean test imports & backward compatibility
InMemoryStudyStore = InMemoryStudyRepository
DraftPracticeSessionState = StudySessionData
StudySetRecord = StudySetData

router = APIRouter(prefix="/api/study", tags=["study"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _snapshot_digest(repo: WorkspaceRepository, doc_ids: tuple[str, ...]) -> str:
    return snapshot_digest(repo, doc_ids)


# ---------------------------------------------------------------------------
# Authenticated Workspace & SQLite Context Dependencies
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StudyRuntimeContext:
    workspace_id: str
    learner_id: str
    allowed_doc_ids: frozenset[str]
    repository: WorkspaceRepository

    def to_source_context(self) -> SourceAccessContext:
        return SourceAccessContext(self.workspace_id, self.allowed_doc_ids)

    def to_practice_context(self) -> PracticeAccessContext:
        return PracticeAccessContext(self.learner_id, self.to_source_context())


def resolve_study_context(
    user: User,
    workspace: WorkspaceId,
    repository: ScopedRepository,
) -> StudyRuntimeContext:
    """
    Production dependency resolver backed by Codex `User`, `WorkspaceId`, and `ScopedRepository`.
    Tests that do not run account registration may override `resolve_study_context` + `get_study_store`.
    """
    return StudyRuntimeContext(
        workspace_id=workspace,
        learner_id=str(user["id"]),
        allowed_doc_ids=frozenset(repository.documents.keys()),
        repository=repository,
    )


def get_study_store(workspace: WorkspaceId) -> StudyStoreProtocol:
    """Returns durable per-workspace SQLite Study storage at `workspace-data/<uuid>/study.sqlite`."""
    return SQLiteStudyRepository(workspace_directory(workspace) / "study.sqlite")


def default_provider_factory(
    study_format: Literal["quiz", "flashcards"],
    style: Literal["learning", "cloze"],
) -> tuple[Any, str, bool]:
    """
    Builds the active F2 generator strictly from `settings.llm_provider` (no silent cross-vendor fallback).
    Returns `(provider, engine_name, offline_extractive)`.
    """
    return build_default_study_provider(study_format, style)


def resolve_study_provider(
    request: Request,
    study_format: Literal["quiz", "flashcards"],
    style: Literal["learning", "cloze"],
) -> tuple[Any, str, bool]:
    custom = getattr(request.app.state, "study_provider_factory", None)
    if callable(custom):
        return custom(study_format, style)
    return default_provider_factory(study_format, style)


def resolve_study_queue(request: Request) -> StudyQueueProtocol:
    custom = getattr(request.app.state, "study_queue", None)
    if custom is not None:
        return custom
    return get_default_study_queue()


def _hydrated_practice_service(
    repository: WorkspaceRepository,
    session_state: StudySessionData | None = None,
) -> tuple[InMemoryPracticeRepository, F2PracticeService]:
    """Rehydrates a durable SQLite Q06 session into `F2PracticeService` for stateless/restarted workers."""
    p_repo = InMemoryPracticeRepository()
    if session_state is not None and session_state.practice_mode in ("verified_practice", "verified_subset"):
        if session_state.kind == "quiz":
            assert isinstance(session_state.resource, QuizSet)
            p_repo.create(
                QuizPracticeSession(
                    session_id=session_state.session_id,
                    workspace_id=session_state.workspace_id,
                    learner_id=session_state.learner_id,
                    quiz=session_state.resource,
                    resource_digest=session_state.resource_digest,
                    source_snapshot_digest=session_state.source_snapshot_digest,
                    submission=session_state.submission,
                )
            )
        else:
            assert isinstance(session_state.resource, FlashcardDeck)
            p_repo.create(
                FlashcardPracticeSession(
                    session_id=session_state.session_id,
                    workspace_id=session_state.workspace_id,
                    learner_id=session_state.learner_id,
                    deck=session_state.resource,
                    resource_digest=session_state.resource_digest,
                    source_snapshot_digest=session_state.source_snapshot_digest,
                    current_index=session_state.current_index,
                    revealed=session_state.revealed,
                )
            )
    return p_repo, F2PracticeService(repository, sessions=p_repo)


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PrepareStudySourcesRequest(StrictModel):
    selected_doc_ids: list[str] | None = None
    study_format: Literal["quiz", "flashcards"] = "quiz"
    requested_count: int = Field(default=6, ge=1, le=20)


class GenerateStudySetRequest(StrictModel):
    kind: Literal["quiz", "flashcards"] = "quiz"
    source_ids: list[str] = Field(min_length=1)
    count: int = Field(default=6, ge=1, le=20)
    difficulty: Literal["foundation", "standard", "challenge"] = "standard"
    focus: Literal["balanced", "definitions", "applications", "weak"] = "balanced"
    language: Literal["vi", "en"] = "vi"
    style: Literal["learning", "cloze"] = "learning"
    title: str | None = None
    idempotency_key: str | None = None


class RenameStudySetRequest(StrictModel):
    title: str = Field(min_length=1, max_length=120)


class StartPracticeRequest(StrictModel):
    session_id: str | None = None
    allow_unverified_review: bool = False


class SubmitQuizPracticeRequest(StrictModel):
    answers: list[dict[str, str]] = Field(default_factory=list)


class FlashcardActionRequest(StrictModel):
    action: Literal["flip", "next", "previous", "mastered"]
    card_id: str = Field(min_length=1)
    mastered: bool | None = None


# ---------------------------------------------------------------------------
# Serialization Helpers (Q06 Secret/Quote Non-Leak Guarantees)
# ---------------------------------------------------------------------------

def _source_locator(ref: SourceRef, repo: WorkspaceRepository) -> dict[str, Any]:
    doc = repo.documents.get(ref.doc_id)
    return {
        "doc_id": ref.doc_id,
        "doc_name": doc.doc_name if doc else None,
        "page_number": ref.page_number,
        "start_line": ref.start_line,
        "end_line": ref.end_line,
    }


def _serialize_source_ref(ref: SourceRef, repo: WorkspaceRepository) -> dict[str, Any]:
    return {
        **_source_locator(ref, repo),
        "doc_version": ref.doc_version,
        "doc_hash": ref.doc_hash,
        "chunk_id": ref.chunk_id,
        "evidence_quote": ref.evidence_quote,
        "verification_status": ref.verification_status,
    }


def _study_error_to_http(code: str, message: str) -> HTTPException:
    if code in (
        "PROVIDER_UNAVAILABLE",
        "PROVIDER_TIMEOUT",
        "PROVIDER_NOT_CONFIGURED",
        "PROVIDER_AUTH_FAILED",
        "PROVIDER_MODEL_NOT_FOUND",
        "STUDY_QUEUE_UNAVAILABLE",
    ):
        status = 503
    elif code == "PROVIDER_RATE_LIMITED":
        status = 429
    elif code in (
        "SOURCE_CHANGED",
        "RESOURCE_CHANGED",
        "ALREADY_SUBMITTED",
        "RESOURCE_NOT_READY",
        "IDEMPOTENCY_CONFLICT",
    ):
        status = 409
    elif code in ("SESSION_NOT_FOUND", "SOURCE_NOT_FOUND", "UNSAFE_SOURCE_SCOPE", "JOB_NOT_FOUND"):
        status = 404
    elif code in (
        "INVALID_REQUEST",
        "INVALID_SUBMISSION",
        "INVALID_CONTEXT",
        "NAVIGATION_BOUNDARY",
        "CARD_MISMATCH",
        "NO_SOURCES_SELECTED",
    ):
        status = 400
    else:
        status = 422
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _serialize_set_public(
    record: StudySetData,
    repo: WorkspaceRepository,
) -> dict[str, Any]:
    current_digest = _snapshot_digest(repo, record.source_ids)
    stale = current_digest != record.source_snapshot_digest

    item_receipts = {it.item_id: it for it in record.validation.items}
    public_items: list[dict[str, Any]] = []

    if isinstance(record.resource, QuizSet):
        for pos, q in enumerate(record.resource.questions):
            vr = item_receipts.get(q.question_id)
            public_items.append(
                {
                    "item_id": q.question_id,
                    "position": pos,
                    "kind": "quiz",
                    "prompt": q.question,
                    "options": [{"option_id": o.option_id, "text": o.text} for o in q.options],
                    # NEVER expose correct_option_id, explanation, or evidence_quote before submission!
                    "source_locators": [_source_locator(ref, repo) for ref in q.source_refs],
                    "support_status": vr.support_status if vr else "REVIEW_REQUIRED",
                    "support_code": vr.issues[0].code if (vr and vr.issues) else None,
                    "support_message": vr.issues[0].message if (vr and vr.issues) else None,
                }
            )
    else:
        for pos, c in enumerate(record.resource.cards):
            vr = item_receipts.get(c.card_id)
            public_items.append(
                {
                    "item_id": c.card_id,
                    "position": pos,
                    "kind": "flashcards",
                    "prompt": c.front,
                    # NEVER expose back/evidence_quote before card is flipped in practice!
                    "mastered": c.card_id in record.mastered_ids,
                    "source_locators": [_source_locator(ref, repo) for ref in c.source_refs],
                    "support_status": vr.support_status if vr else "REVIEW_REQUIRED",
                    "support_code": vr.issues[0].code if (vr and vr.issues) else None,
                    "support_message": vr.issues[0].message if (vr and vr.issues) else None,
                }
            )

    verified_count = sum(1 for it in record.validation.items if it.support_status == "SUPPORTED")
    review_count = sum(1 for it in record.validation.items if it.support_status == "REVIEW_REQUIRED")
    rejected_count = sum(1 for it in record.validation.items if it.support_status == "REJECTED")

    return {
        "set_id": record.set_id,
        "workspace_id": record.workspace_id,
        "title": record.title,
        "kind": record.kind,
        "status": record.status,
        "engine": record.engine,
        "offline_extractive": record.offline_extractive,
        "release_ready": record.validation.release_ready,
        "validation_message": record.validation.message,
        "stale": stale,
        "config": record.config,
        "source_ids": list(record.source_ids),
        "source_snapshot_digest": record.source_snapshot_digest,
        "resource_digest": record.validation.resource_digest,
        "item_count": len(public_items),
        "verified_count": verified_count,
        "review_required_count": review_count,
        "rejected_count": rejected_count,
        "mastered_ids": sorted(record.mastered_ids),
        "last_score_percent": record.last_score_percent,
        "last_result": record.last_result,
        "active_session_id": record.active_session_id,
        "generation_issues": list(record.generation_issues),
        "source_issues": list(record.source_issues),
        "items": public_items,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def _serialize_job_public(job: StudyJobData) -> dict[str, Any]:
    """Serializes a Study job without leaking internal worker `attempt_token` fencing secrets."""
    return {
        "job_id": job.job_id,
        "workspace_id": job.workspace_id,
        "kind": job.kind,
        "title": job.title,
        "status": job.status,
        "set_id": job.set_id,
        "config": job.config,
        "source_ids": list(job.source_ids),
        "source_snapshot_digest": job.source_snapshot_digest,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }


def _serialize_generate_async_payload(
    job: StudyJobData,
    record: StudySetData | None,
    repo: WorkspaceRepository,
) -> dict[str, Any]:
    if job.status == "DONE" and record is not None:
        message = record.validation.message
    elif job.status == "FAILED":
        message = job.error_message or "Tạo bộ học thất bại."
    else:
        message = "Đã đưa yêu cầu tạo bộ học vào hàng đợi xử lý."
    return {
        "status": job.status,
        "message": message,
        "job_id": job.job_id,
        "set_id": job.set_id,
        "job": _serialize_job_public(job),
        "study_set": _serialize_set_public(record, repo) if record is not None else None,
    }


def _quiz_practice_view_payload(
    session_state: StudySessionData,
    questions: tuple[Any, ...],
    requested_count: int,
    status: Literal["IN_PROGRESS", "SUBMITTED"],
    set_id: str,
    validation: StudyValidationResult,
) -> dict[str, Any]:
    item_receipts = {it.item_id: it for it in validation.items}
    return {
        "session_id": session_state.session_id,
        "set_id": set_id,
        "kind": "quiz",
        "status": status,
        "practice_mode": session_state.practice_mode,
        "is_verified": session_state.is_verified,
        "requested_count": requested_count,
        "actual_count": len(questions),
        "questions": [
            {
                "question_id": q.question_id,
                "question": q.question,
                "options": [{"option_id": o.option_id, "text": o.text} for o in q.options],
                "support_status": item_receipts[q.question_id].support_status
                if q.question_id in item_receipts
                else ("SUPPORTED" if session_state.is_verified else "REVIEW_REQUIRED"),
            }
            for q in questions
        ],
        "result": session_state.last_result if status == "SUBMITTED" else None,
    }


def _flashcard_view_payload(
    session_state: StudySessionData,
    view: FlashcardFrontView | FlashcardBackView | None,
    record: StudySetData,
    repo: WorkspaceRepository,
) -> dict[str, Any]:
    if view is not None:
        revealed = isinstance(view, FlashcardBackView)
        current_index = view.current_index
        actual_count = view.actual_count
        card_id = view.card_id
        front = view.front
        back = view.back if revealed else None
        refs = [_serialize_source_ref(r, repo) for r in view.source_refs] if revealed else None
    else:
        assert isinstance(session_state.resource, FlashcardDeck)
        deck = session_state.resource
        card = deck.cards[session_state.current_index]
        revealed = session_state.revealed
        current_index = session_state.current_index
        actual_count = len(deck.cards)
        card_id = card.card_id
        front = card.front
        back = card.back if revealed else None
        refs = [_serialize_source_ref(r, repo) for r in card.source_refs] if revealed else None

    item_receipts = {it.item_id: it for it in record.validation.items}
    vr = item_receipts.get(card_id)
    return {
        "session_id": session_state.session_id,
        "set_id": record.set_id,
        "kind": "flashcards",
        "practice_mode": session_state.practice_mode,
        "is_verified": session_state.is_verified,
        "actual_count": actual_count,
        "current_index": current_index,
        "card_id": card_id,
        "front": front,
        "revealed": revealed,
        "back": back,
        "source_refs": refs,
        "support_status": vr.support_status
        if vr
        else ("SUPPORTED" if session_state.is_verified else "REVIEW_REQUIRED"),
        "mastered_ids": sorted(record.mastered_ids),
    }


# ---------------------------------------------------------------------------
# Routes (Q02 -> Q06)
# ---------------------------------------------------------------------------

@router.post("/sources/prepare")
def prepare_study_sources(
    req: PrepareStudySourcesRequest,
    context: StudyRuntimeContext = Depends(resolve_study_context),
) -> dict[str, Any]:
    doc_ids = (
        req.selected_doc_ids
        if req.selected_doc_ids is not None
        else sorted(context.allowed_doc_ids)
    )
    if not doc_ids:
        raise _study_error_to_http("NO_SOURCES_SELECTED", "Chưa có tài liệu nào được chọn hoặc sẵn sàng trong workspace.")
    if any(doc_id not in context.allowed_doc_ids for doc_id in doc_ids):
        raise _study_error_to_http("SOURCE_NOT_FOUND", "Source not found in this workspace.")
    try:
        selection = StudySourceSelection(
            selected_doc_ids=doc_ids,
            study_format=StudyFormat(req.study_format),
            requested_count=req.requested_count,
        )
        prepared = F2SourceService(context.repository).prepare_sources(
            selection,
            context=context.to_source_context(),
        )
    except (ValidationError, ValueError) as exc:
        raise _study_error_to_http("INVALID_REQUEST", str(exc)) from exc
    except SourcePreparationError as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc

    return {
        "workspace_id": context.workspace_id,
        "status": prepared.status,
        "message": prepared.message,
        "selected_doc_ids": list(prepared.selection.selected_doc_ids),
        "source_snapshot_digest": _snapshot_digest(context.repository, prepared.selection.selected_doc_ids),
        "passages_count": len(prepared.passages),
        "learning_objectives": [
            {
                "objective_id": o.objective_id,
                "kind": o.kind,
                "title": o.title,
                "source_ids": list(o.source_ids),
            }
            for o in prepared.learning_objectives
        ],
        "issues": [
            {"code": iss.code, "message": iss.message, "doc_id": iss.doc_id}
            for iss in prepared.issues
        ],
    }


@router.get("/health")
def study_queue_health(
    queue: StudyQueueProtocol = Depends(resolve_study_queue),
) -> dict[str, Any]:
    info = queue.health()
    degraded = info.get("mode") == "rq_redis" and (
        not info.get("redis_ok") or not info.get("worker_alive")
    )
    return {
        "status": "degraded" if degraded else "ok",
        **info,
    }


@router.get("/jobs")
def list_study_jobs(
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    jobs = store.list_jobs(context.workspace_id, context.learner_id)
    return {
        "workspace_id": context.workspace_id,
        "jobs": [_serialize_job_public(j) for j in jobs],
    }


@router.get("/jobs/{job_id}")
def get_study_job(
    job_id: str,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    job = store.get_job(job_id, context.workspace_id, context.learner_id)
    if job is None:
        raise _study_error_to_http("JOB_NOT_FOUND", "Study job not found.")
    record = store.get_set(job.set_id, context.workspace_id) if job.set_id else None
    return {
        "workspace_id": context.workspace_id,
        "job": _serialize_job_public(job),
        "study_set": _serialize_set_public(record, context.repository) if record is not None else None,
    }


@router.post("/sets/generate")
def generate_study_set(
    req: GenerateStudySetRequest,
    request: Request,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
    queue: StudyQueueProtocol = Depends(resolve_study_queue),
) -> Any:
    if any(doc_id not in context.allowed_doc_ids for doc_id in req.source_ids):
        raise _study_error_to_http("SOURCE_NOT_FOUND", "Source not found in this workspace.")
    try:
        selection = StudySourceSelection(
            selected_doc_ids=req.source_ids,
            study_format=StudyFormat(req.kind),
            requested_count=req.count,
        )
        prepared = F2SourceService(context.repository).prepare_sources(
            selection,
            context=context.to_source_context(),
        )
    except (ValidationError, ValueError) as exc:
        raise _study_error_to_http("INVALID_REQUEST", str(exc)) from exc
    except SourcePreparationError as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc

    if queue.is_enabled():
        selected_doc_ids = prepared.selection.selected_doc_ids
        digest = _snapshot_digest(context.repository, selected_doc_ids)
        raw_key = (idempotency_key_header or req.idempotency_key or "").strip()
        effective_key = raw_key or f"auto:{uuid4()}"
        payload_hash = canonical_request_payload_hash(
            kind=req.kind,
            source_ids=selected_doc_ids,
            count=req.count,
            difficulty=req.difficulty,
            focus=req.focus,
            language=req.language,
            style=req.style,
            title=req.title,
        )

        if raw_key:
            existing_by_key = store.get_job_by_idempotency_key(
                context.workspace_id,
                context.learner_id,
                raw_key,
            )
            if existing_by_key is not None:
                if existing_by_key.request_payload_hash != payload_hash:
                    raise _study_error_to_http(
                        "IDEMPOTENCY_CONFLICT",
                        "Idempotency-Key đã được dùng cho yêu cầu có cấu hình khác.",
                    )
                if existing_by_key.status == "PENDING" and queue.is_healthy():
                    try:
                        queue.enqueue_study_job(context.workspace_id, existing_by_key.job_id)
                    except StudyQueueUnavailableError as exc:
                        logger.warning("Re-enqueue during idempotent retry failed: %s", exc)
                set_record = (
                    store.get_set(existing_by_key.set_id, context.workspace_id)
                    if existing_by_key.set_id
                    else None
                )
                return JSONResponse(
                    status_code=202,
                    content=_serialize_generate_async_payload(
                        existing_by_key,
                        set_record,
                        context.repository,
                    ),
                )

        if not queue.is_healthy():
            raise _study_error_to_http(
                "STUDY_QUEUE_UNAVAILABLE",
                "Hàng đợi tạo bộ học (Redis) hiện chưa sẵn sàng. Vui lòng thử lại sau.",
            )

        candidate = make_new_study_job(
            workspace_id=context.workspace_id,
            learner_id=context.learner_id,
            kind=req.kind,
            title=req.title,
            config={
                "kind": req.kind,
                "source_ids": list(selected_doc_ids),
                "count": req.count,
                "difficulty": req.difficulty,
                "focus": req.focus,
                "language": req.language,
                "style": req.style,
            },
            request_payload_hash=payload_hash,
            idempotency_key=effective_key,
            source_ids=selected_doc_ids,
            source_snapshot_digest=digest,
        )
        # Study jobs run in a worker on the server-wide provider, so bill the requester up front
        # when that provider is Gemini; the reservation is returned if no new job is created.
        reservation = None
        if settings.quota_enabled and (settings.llm_provider or "").lower() == "gemini" \
                and os.getenv("WORKSPACE_OFFLINE_ONLY", "false").lower() != "true":
            reservation = quota_service.reserve(
                context.learner_id, settings.quota_study_job_cost, action="study_job", model=settings.gemini_model
            )
        try:
            job, created = store.enqueue_or_get_job(candidate)
        except StudyJobConflictError as exc:
            if reservation:
                quota_service.refund(reservation)
            raise _study_error_to_http(exc.code, exc.message) from exc
        if reservation and not created:
            quota_service.refund(reservation)

        if created:
            try:
                queue.enqueue_study_job(context.workspace_id, job.job_id)
            except StudyQueueUnavailableError as exc:
                logger.warning(
                    "Committed PENDING study job %s but Redis enqueue failed (will reconcile): %s",
                    job.job_id,
                    exc,
                )

        set_record = store.get_set(job.set_id, context.workspace_id) if job.set_id else None
        return JSONResponse(
            status_code=202,
            content=_serialize_generate_async_payload(job, set_record, context.repository),
        )

    try:
        outcome = generate_and_validate_study_set(
            workspace_id=context.workspace_id,
            learner_id=context.learner_id,
            repository=context.repository,
            prepared=prepared,
            provider_factory=lambda fmt, stl: resolve_study_provider(request, fmt, stl),
            kind=req.kind,
            count=req.count,
            difficulty=req.difficulty,
            focus=req.focus,
            language=req.language,
            style=req.style,
            title=req.title,
            source_snapshot_digest=_snapshot_digest(context.repository, prepared.selection.selected_doc_ids),
        )
    except StudyProviderError as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc
    except (QuizGenerationError, FlashcardGenerationError) as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc

    issues_list = list(outcome.generation_issues)
    source_issues_list = list(outcome.source_issues)

    if outcome.record is None:
        if any("PROVIDER_" in (iss.get("code") or "") for iss in issues_list):
            code = next(iss["code"] for iss in issues_list if "PROVIDER_" in (iss.get("code") or ""))
            msg = next(iss["message"] for iss in issues_list if iss["code"] == code)
            raise _study_error_to_http(code, msg)
        return {
            "status": outcome.status,
            "message": outcome.message,
            "engine": outcome.engine,
            "offline_extractive": outcome.offline_extractive,
            "generation_issues": issues_list,
            "source_issues": source_issues_list,
            "study_set": None,
        }

    store.save_set(outcome.record)
    return {
        "status": outcome.record.status,
        "message": outcome.message,
        "engine": outcome.engine,
        "offline_extractive": outcome.offline_extractive,
        "generation_issues": issues_list,
        "source_issues": source_issues_list,
        "study_set": _serialize_set_public(outcome.record, context.repository),
    }


@router.get("/sets")
def list_study_sets(
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    records = store.list_sets(context.workspace_id)
    return {
        "workspace_id": context.workspace_id,
        "sets": [_serialize_set_public(r, context.repository) for r in records],
    }


@router.get("/sets/{set_id}")
def get_study_set(
    set_id: str,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    record = store.get_set(set_id, context.workspace_id)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})
    return _serialize_set_public(record, context.repository)


@router.patch("/sets/{set_id}")
def rename_study_set(
    set_id: str,
    req: RenameStudySetRequest,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    record = store.get_set(set_id, context.workspace_id)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})
    record.title = req.title.strip()
    record.updated_at = _now_iso()
    store.save_set(record)
    return _serialize_set_public(record, context.repository)


@router.delete("/sets/{set_id}")
def delete_study_set(
    set_id: str,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    if not store.delete_set(set_id, context.workspace_id):
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})
    return {"status": "DELETED", "set_id": set_id}


@router.post("/sets/{set_id}/practice/start")
def start_study_practice(
    set_id: str,
    req: StartPracticeRequest,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    record = store.get_set(set_id, context.workspace_id)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})

    current_digest = _snapshot_digest(context.repository, record.source_ids)
    if current_digest != record.source_snapshot_digest:
        raise _study_error_to_http(
            "SOURCE_CHANGED",
            "Tài liệu nguồn đã thay đổi phiên bản/nội dung hoặc bị xóa. Hãy tạo lại bộ học mới.",
        )

    p_ctx = context.to_practice_context()

    # Resume existing session from durable store (including across restarts!)
    if req.session_id:
        existing = store.get_session(req.session_id, context.workspace_id, context.learner_id)
        if (existing is not None and existing.set_id == set_id
                and not (req.allow_unverified_review and existing.practice_mode == "verified_subset")):
            if existing.practice_mode in ("verified_practice", "verified_subset"):
                _, practice_svc = _hydrated_practice_service(context.repository, existing)
                try:
                    if existing.kind == "quiz":
                        view = practice_svc.get_quiz(existing.session_id, context=p_ctx)
                        assert isinstance(existing.resource, QuizSet)
                        return _quiz_practice_view_payload(
                            existing,
                            existing.resource.questions,
                            existing.resource.selection.requested_count,
                            view.status,
                            set_id,
                            record.validation,
                        )
                    view = practice_svc.get_flashcard(existing.session_id, context=p_ctx)
                    return _flashcard_view_payload(existing, view, record, context.repository)
                except PracticeError as exc:
                    raise _study_error_to_http(exc.code, str(exc)) from exc
            else:
                if existing.kind == "quiz":
                    assert isinstance(existing.resource, QuizSet)
                    status: Literal["IN_PROGRESS", "SUBMITTED"] = (
                        "SUBMITTED" if existing.submission is not None else "IN_PROGRESS"
                    )
                    return _quiz_practice_view_payload(
                        existing,
                        existing.resource.questions,
                        existing.resource.selection.requested_count,
                        status,
                        set_id,
                        record.validation,
                    )
                return _flashcard_view_payload(existing, None, record, context.repository)

    draft_svc = F2StudyDraftService(context.repository)
    try:
        review = draft_svc.review(record.resource, context=context.to_source_context())
    except StudyDraftError as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc

    receipt = review.validation
    _, practice_svc = _hydrated_practice_service(context.repository)

    if receipt.release_ready:
        try:
            if isinstance(record.resource, QuizSet):
                view = practice_svc.start_quiz(record.resource, context=p_ctx)
                state = StudySessionData(
                    session_id=view.session_id,
                    set_id=set_id,
                    workspace_id=context.workspace_id,
                    learner_id=context.learner_id,
                    kind="quiz",
                    practice_mode="verified_practice",
                    is_verified=True,
                    resource=record.resource,
                    resource_digest=receipt.resource_digest,
                    source_snapshot_digest=receipt.source_snapshot_digest or current_digest,
                )
                store.save_session(state)
                record.active_session_id = state.session_id
                store.save_set(record)
                return _quiz_practice_view_payload(
                    state,
                    record.resource.questions,
                    record.resource.selection.requested_count,
                    "IN_PROGRESS",
                    set_id,
                    receipt,
                )
            view = practice_svc.start_flashcards(record.resource, context=p_ctx)
            state = StudySessionData(
                session_id=view.session_id,
                set_id=set_id,
                workspace_id=context.workspace_id,
                learner_id=context.learner_id,
                kind="flashcards",
                practice_mode="verified_practice",
                is_verified=True,
                resource=record.resource,
                resource_digest=receipt.resource_digest,
                source_snapshot_digest=receipt.source_snapshot_digest or current_digest,
            )
            store.save_session(state)
            record.active_session_id = state.session_id
            store.save_set(record)
            return _flashcard_view_payload(state, view, record, context.repository)
        except PracticeError as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

    if review.verified_item_ids and not req.allow_unverified_review:
        try:
            subset = draft_svc.verified_subset(record.resource, context=context.to_source_context())
            subset_receipt = (
                F2StudyValidationService(context.repository).validate_quiz(
                    subset, workspace_id=context.workspace_id, context=context.to_source_context()
                )
                if isinstance(subset, QuizSet)
                else F2StudyValidationService(context.repository).validate_flashcards(
                    subset, workspace_id=context.workspace_id, context=context.to_source_context()
                )
            )
            if isinstance(subset, QuizSet):
                view = practice_svc.start_quiz(subset, context=p_ctx)
                state = StudySessionData(
                    session_id=view.session_id,
                    set_id=set_id,
                    workspace_id=context.workspace_id,
                    learner_id=context.learner_id,
                    kind="quiz",
                    practice_mode="verified_subset",
                    is_verified=True,
                    resource=subset,
                    resource_digest=subset_receipt.resource_digest,
                    source_snapshot_digest=subset_receipt.source_snapshot_digest or current_digest,
                )
                store.save_session(state)
                record.active_session_id = state.session_id
                store.save_set(record)
                return _quiz_practice_view_payload(
                    state,
                    subset.questions,
                    subset.selection.requested_count,
                    "IN_PROGRESS",
                    set_id,
                    subset_receipt,
                )
            view = practice_svc.start_flashcards(subset, context=p_ctx)
            state = StudySessionData(
                session_id=view.session_id,
                set_id=set_id,
                workspace_id=context.workspace_id,
                learner_id=context.learner_id,
                kind="flashcards",
                practice_mode="verified_subset",
                is_verified=True,
                resource=subset,
                resource_digest=subset_receipt.resource_digest,
                source_snapshot_digest=subset_receipt.source_snapshot_digest or current_digest,
            )
            store.save_session(state)
            record.active_session_id = state.session_id
            store.save_set(record)
            return _flashcard_view_payload(state, view, record, context.repository)
        except (StudyDraftError, PracticeError) as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

    has_blocking_issue = (
        receipt.status == "REJECTED"
        or bool(receipt.issues)
        or receipt.structure_status != "VALID"
        or any(it.source_status != "MATCHED" for it in receipt.items)
        or any(iss.code == "MATH_REASONING_DEFERRED" for it in receipt.items for iss in it.issues)
    )
    if has_blocking_issue:
        raise _study_error_to_http("RESOURCE_NOT_READY", receipt.message)

    if not req.allow_unverified_review:
        raise _study_error_to_http(
            "RESOURCE_NOT_READY",
            "Bộ học đang ở trạng thái REVIEW_REQUIRED (chưa chứng minh tự động được đáp án/giải thích). Xác nhận chế độ xem nháp để tự rà soát theo trích dẫn nguồn.",
        )

    state = StudySessionData(
        session_id=str(uuid4()),
        set_id=set_id,
        workspace_id=context.workspace_id,
        learner_id=context.learner_id,
        kind=record.kind,
        practice_mode="unverified_draft",
        is_verified=False,
        resource=record.resource,
        resource_digest=receipt.resource_digest,
        source_snapshot_digest=current_digest,
    )
    store.save_session(state)
    record.active_session_id = state.session_id
    store.save_set(record)

    if isinstance(record.resource, QuizSet):
        return _quiz_practice_view_payload(
            state,
            record.resource.questions,
            record.resource.selection.requested_count,
            "IN_PROGRESS",
            set_id,
            receipt,
        )
    return _flashcard_view_payload(state, None, record, context.repository)


@router.post("/practice/{session_id}/submit")
def submit_quiz_practice(
    session_id: str,
    req: SubmitQuizPracticeRequest,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    session = store.get_session(session_id, context.workspace_id, context.learner_id)
    if session is None or session.kind != "quiz":
        raise _study_error_to_http("SESSION_NOT_FOUND", "Không tìm thấy phiên làm quiz trong phạm vi của bạn.")

    record = store.get_set(session.set_id, context.workspace_id)
    if record is None:
        raise _study_error_to_http("SESSION_NOT_FOUND", "Bộ học của phiên không còn tồn tại.")

    current_digest = _snapshot_digest(context.repository, record.source_ids)
    if current_digest != record.source_snapshot_digest:
        raise _study_error_to_http("SOURCE_CHANGED", "Tài liệu nguồn đã thay đổi sau khi bắt đầu làm bài. Hãy tạo lại bộ học.")

    try:
        submission = QuizSubmission(
            answers=tuple(
                QuizAnswer(question_id=str(a.get("question_id", "")), option_id=str(a.get("option_id", "")))
                for a in req.answers
            )
        )
    except (ValidationError, ValueError) as exc:
        raise _study_error_to_http("INVALID_SUBMISSION", "Dữ liệu nộp bài không hợp lệ.") from exc

    p_ctx = context.to_practice_context()

    if session.practice_mode in ("verified_practice", "verified_subset"):
        p_repo, practice_svc = _hydrated_practice_service(context.repository, session)
        try:
            result = practice_svc.submit_quiz(session_id, submission, context=p_ctx)
        except PracticeError as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

        mem_session = p_repo.get(session_id)
        canonical = mem_session.submission if isinstance(mem_session, QuizPracticeSession) else submission
        payload = {
            "session_id": result.session_id,
            "set_id": record.set_id,
            "practice_mode": session.practice_mode,
            "is_verified": True,
            "total_count": result.total_count,
            "answered_count": result.answered_count,
            "correct_count": result.correct_count,
            "score_percent": result.score_percent,
            "items": [
                {
                    "question_id": it.question_id,
                    "selected_option_id": it.selected_option_id,
                    "correct_option_id": it.correct_option_id,
                    "is_correct": it.is_correct,
                    "explanation": it.explanation,
                    "support_status": "SUPPORTED",
                    "source_refs": [_serialize_source_ref(r, context.repository) for r in it.source_refs],
                }
                for it in result.items
            ],
        }
    else:
        assert isinstance(session.resource, QuizSet)
        canonical = QuizSubmission(
            answers=tuple(sorted(submission.answers, key=lambda a: a.question_id))
        )
        if session.submission is not None:
            prev = QuizSubmission(
                answers=tuple(sorted(session.submission.answers, key=lambda a: a.question_id))
            )
            if canonical != prev:
                raise _study_error_to_http(
                    "ALREADY_SUBMITTED",
                    "Phiên đã nộp bài; hãy bắt đầu phiên mới để làm lại.",
                )
            assert session.last_result is not None
            return session.last_result

        draft_svc = F2StudyDraftService(context.repository)
        try:
            preview = draft_svc.preview_quiz(
                session.resource,
                context=context.to_source_context(),
                submission=canonical,
            )
        except StudyDraftError as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

        assert preview.result is not None
        item_receipts = {it.item_id: it for it in record.validation.items}
        payload = {
            "session_id": session.session_id,
            "set_id": record.set_id,
            "practice_mode": "unverified_draft",
            "is_verified": False,
            "total_count": preview.result.total_count,
            "answered_count": preview.result.answered_count,
            "correct_count": preview.result.matching_count,
            "score_percent": preview.result.match_percent,
            "items": [
                {
                    "question_id": it.question_id,
                    "selected_option_id": it.selected_option_id,
                    "correct_option_id": it.proposed_option_id,
                    "is_correct": it.matches_proposed,
                    "explanation": it.explanation,
                    "support_status": item_receipts[it.question_id].support_status
                    if it.question_id in item_receipts
                    else "REVIEW_REQUIRED",
                    "source_refs": [_serialize_source_ref(r, context.repository) for r in it.source_refs],
                }
                for it in preview.result.items
            ],
        }

    updated_session = replace(
        session,
        submission=canonical,
        last_result=payload,
        updated_at=_now_iso(),
    )
    store.save_session(updated_session)
    record.last_score_percent = float(payload["score_percent"])
    record.last_result = payload
    record.updated_at = _now_iso()
    store.save_set(record)
    return payload


@router.post("/practice/{session_id}/flashcard")
def flashcard_practice_action(
    session_id: str,
    req: FlashcardActionRequest,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: StudyStoreProtocol = Depends(get_study_store),
) -> dict[str, Any]:
    session = store.get_session(session_id, context.workspace_id, context.learner_id)
    if session is None or session.kind != "flashcards":
        raise _study_error_to_http("SESSION_NOT_FOUND", "Không tìm thấy phiên flashcard trong phạm vi của bạn.")

    record = store.get_set(session.set_id, context.workspace_id)
    if record is None:
        raise _study_error_to_http("SESSION_NOT_FOUND", "Bộ thẻ của phiên không còn tồn tại.")

    current_digest = _snapshot_digest(context.repository, record.source_ids)
    if current_digest != record.source_snapshot_digest:
        raise _study_error_to_http("SOURCE_CHANGED", "Tài liệu nguồn đã thay đổi sau khi mở bộ thẻ. Hãy tạo lại bộ thẻ.")

    p_ctx = context.to_practice_context()

    if req.action == "mastered":
        assert isinstance(session.resource, FlashcardDeck)
        valid_ids = {c.card_id for c in session.resource.cards}
        if req.card_id not in valid_ids:
            raise _study_error_to_http("CARD_MISMATCH", "Mã thẻ không thuộc phiên hiện tại.")
        want_mastered = req.mastered if req.mastered is not None else (req.card_id not in record.mastered_ids)
        if want_mastered:
            record.mastered_ids.add(req.card_id)
        else:
            record.mastered_ids.discard(req.card_id)
        record.updated_at = _now_iso()
        store.save_set(record)

        if session.practice_mode in ("verified_practice", "verified_subset"):
            _, practice_svc = _hydrated_practice_service(context.repository, session)
            try:
                view = practice_svc.get_flashcard(session_id, context=p_ctx)
                return _flashcard_view_payload(session, view, record, context.repository)
            except PracticeError as exc:
                raise _study_error_to_http(exc.code, str(exc)) from exc
        return _flashcard_view_payload(session, None, record, context.repository)

    if session.practice_mode in ("verified_practice", "verified_subset"):
        p_repo, practice_svc = _hydrated_practice_service(context.repository, session)
        try:
            if req.action == "flip":
                view = practice_svc.flip_flashcard(session_id, card_id=req.card_id, context=p_ctx)
            else:
                direction = "next" if req.action == "next" else "previous"
                view = practice_svc.move_flashcard(session_id, direction, card_id=req.card_id, context=p_ctx)
            mem_session = p_repo.get(session_id)
            if isinstance(mem_session, FlashcardPracticeSession):
                updated_sess = replace(
                    session,
                    current_index=mem_session.current_index,
                    revealed=mem_session.revealed,
                    updated_at=_now_iso(),
                )
                store.save_session(updated_sess)
            else:
                updated_sess = session
            return _flashcard_view_payload(updated_sess, view, record, context.repository)
        except PracticeError as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

    assert isinstance(session.resource, FlashcardDeck)
    cards = session.resource.cards
    if req.card_id != cards[session.current_index].card_id:
        raise _study_error_to_http("CARD_MISMATCH", "Thẻ hiện tại đã thay đổi; hãy tải lại trước khi thao tác.")

    if req.action == "flip":
        updated = replace(session, revealed=not session.revealed, updated_at=_now_iso())
    elif req.action in ("next", "previous"):
        next_idx = session.current_index + (1 if req.action == "next" else -1)
        if next_idx < 0 or next_idx >= len(cards):
            raise _study_error_to_http("NAVIGATION_BOUNDARY", "Đã tới đầu hoặc cuối bộ flashcard.")
        updated = replace(session, current_index=next_idx, revealed=False, updated_at=_now_iso())
    else:
        updated = session

    store.save_session(updated)
    return _flashcard_view_payload(updated, None, record, context.repository)
