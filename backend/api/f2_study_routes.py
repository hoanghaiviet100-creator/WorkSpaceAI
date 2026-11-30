"""F2 Study API Router (Q02 -> Q06): Source Prep, Generation, Validation & Practice."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
from threading import RLock
from typing import Any, Literal, Protocol
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.core.config import settings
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
from backend.repositories.f2_practice_repository import InMemoryPracticeRepository
from backend.repositories.workspace_repository import WorkspaceRepository, workspace_repository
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
from backend.services.f2_study_validation_service import (
    F2StudyValidationService,
    StudyValidationResult,
)

router = APIRouter(prefix="/api/study", tags=["study"])


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _snapshot_digest(repo: WorkspaceRepository, doc_ids: tuple[str, ...]) -> str:
    rows = []
    for doc_id in sorted(doc_ids):
        doc = repo.documents.get(doc_id)
        if doc is None:
            rows.append({"doc_id": doc_id, "missing": True})
        else:
            rows.append(
                {
                    "doc_id": doc_id,
                    "version": getattr(doc, "version_id", getattr(doc, "doc_version", "")),
                    "hash": getattr(doc, "file_hash", getattr(doc, "doc_hash", "")),
                }
            )
    payload = json.dumps(rows, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# Injectable Context & Persistence Hooks (for Auth / SQLite Integration)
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


class StudyPersistenceAdapter(Protocol):
    """Optional persistence hook mounted on `app.state.study_persistence` by Codex SQLite layer."""

    def save_study_set(self, record: dict[str, Any]) -> None: ...
    def delete_study_set(self, workspace_id: str, set_id: str) -> None: ...
    def save_practice_session(self, session_record: dict[str, Any]) -> None: ...


@dataclass
class DraftPracticeSessionState:
    session_id: str
    set_id: str
    workspace_id: str
    learner_id: str
    kind: Literal["quiz", "flashcards"]
    practice_mode: Literal["verified_practice", "verified_subset", "unverified_draft"]
    is_verified: bool
    resource: QuizSet | FlashcardDeck
    resource_digest: str
    source_snapshot_digest: str
    current_index: int = 0
    revealed: bool = False
    submission: QuizSubmission | None = None
    last_result: dict[str, Any] | None = None
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)


@dataclass
class StudySetRecord:
    set_id: str
    workspace_id: str
    learner_id: str
    title: str
    kind: Literal["quiz", "flashcards"]
    status: Literal["READY", "PARTIAL", "REVIEW_REQUIRED", "ERROR"]
    engine: str
    offline_extractive: bool
    config: dict[str, Any]
    source_ids: tuple[str, ...]
    source_snapshot_digest: str
    resource: QuizSet | FlashcardDeck
    validation: StudyValidationResult
    generation_issues: tuple[dict[str, Any], ...] = ()
    source_issues: tuple[dict[str, Any], ...] = ()
    mastered_ids: set[str] = field(default_factory=set)
    last_score_percent: float | None = None
    last_result: dict[str, Any] | None = None
    active_session_id: str | None = None
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)


class InMemoryStudyStore:
    """Thread-safe workspace-scoped store for study sets & practice sessions."""

    def __init__(self) -> None:
        self._lock = RLock()
        self.sets: dict[str, StudySetRecord] = {}
        self.practice_repo = InMemoryPracticeRepository()
        self.sessions: dict[str, DraftPracticeSessionState] = {}

    def save_set(self, record: StudySetRecord) -> None:
        with self._lock:
            self.sets[record.set_id] = record

    def get_set(self, set_id: str, workspace_id: str) -> StudySetRecord | None:
        with self._lock:
            rec = self.sets.get(set_id)
            if rec is None or rec.workspace_id != workspace_id:
                return None
            return rec

    def list_sets(self, workspace_id: str) -> list[StudySetRecord]:
        with self._lock:
            rows = [r for r in self.sets.values() if r.workspace_id == workspace_id]
            return sorted(rows, key=lambda r: r.updated_at, reverse=True)

    def delete_set(self, set_id: str, workspace_id: str) -> bool:
        with self._lock:
            rec = self.sets.get(set_id)
            if rec is None or rec.workspace_id != workspace_id:
                return False
            del self.sets[set_id]
            stale_sessions = [
                sid
                for sid, st in self.sessions.items()
                if st.set_id == set_id and st.workspace_id == workspace_id
            ]
            for sid in stale_sessions:
                del self.sessions[sid]
            return True

    def save_session(self, state: DraftPracticeSessionState) -> None:
        with self._lock:
            self.sessions[state.session_id] = state

    def get_session(self, session_id: str, workspace_id: str, learner_id: str) -> DraftPracticeSessionState | None:
        with self._lock:
            st = self.sessions.get(session_id)
            if st is None or st.workspace_id != workspace_id or st.learner_id != learner_id:
                return None
            return st


_default_study_store = InMemoryStudyStore()


def get_study_store(request: Request) -> InMemoryStudyStore:
    store = getattr(request.app.state, "study_store", None)
    if isinstance(store, InMemoryStudyStore):
        return store
    return _default_study_store


def _persist_set_if_configured(request: Request, record: StudySetRecord) -> None:
    adapter = getattr(request.app.state, "study_persistence", None)
    if adapter is not None and callable(getattr(adapter, "save_study_set", None)):
        adapter.save_study_set(
            {
                "set_id": record.set_id,
                "workspace_id": record.workspace_id,
                "learner_id": record.learner_id,
                "title": record.title,
                "kind": record.kind,
                "status": record.status,
                "engine": record.engine,
                "config_json": json.dumps(record.config, ensure_ascii=False),
                "source_snapshot_digest": record.source_snapshot_digest,
                "resource_digest": record.validation.resource_digest,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
            }
        )


def resolve_study_context(
    request: Request,
    x_workspace_id: str | None = Header(default=None),
    x_learner_id: str | None = Header(default=None),
) -> StudyRuntimeContext:
    """
    Resolves workspace, learner identity, and document repository.
    Codex Auth/Workspace middleware can override this dependency when integrating SQLite/auth.
    """
    ws_id = (x_workspace_id or "default-workspace").strip() or "default-workspace"
    lr_id = (x_learner_id or "default-learner").strip() or "default-learner"
    repo = getattr(request.app.state, "workspace_repository", workspace_repository)
    return StudyRuntimeContext(
        workspace_id=ws_id,
        learner_id=lr_id,
        allowed_doc_ids=frozenset(repo.documents.keys()),
        repository=repo,
    )


def default_provider_factory(
    study_format: Literal["quiz", "flashcards"],
    style: Literal["learning", "cloze"],
) -> tuple[Any, str, bool]:
    """
    Builds the active F2 generator strictly from `settings.llm_provider` (no silent cross-vendor fallback).
    Returns `(provider, engine_name, offline_extractive)`.
    """
    mode = llm_provider.active_provider_mode()
    if mode == "ollama":
        adapter = OllamaStudyProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
        )
        return SourceContentProvider(adapter, study_format, style=style), "ollama", False
    if mode == "gemini":
        if not settings.gemini_api_key or not settings.gemini_api_key.strip():
            raise StudyProviderError(
                "PROVIDER_NOT_CONFIGURED",
                "Chưa cấu hình GEMINI_API_KEY trên máy chủ.",
            )
        adapter = GeminiStudyProvider(
            api_key=settings.gemini_api_key.strip(),
            model=settings.gemini_model,
        )
        return SourceContentProvider(adapter, study_format, style=style), "gemini", False
    if mode == "offline":
        prov = (
            DeterministicQuizProvider()
            if study_format == "quiz"
            else DeterministicFlashcardProvider()
        )
        return prov, "extractive", True
    prov = (
        DeterministicQuizProvider()
        if study_format == "quiz"
        else DeterministicFlashcardProvider()
    )
    return prov, "mock", False


def resolve_study_provider(
    request: Request,
    study_format: Literal["quiz", "flashcards"],
    style: Literal["learning", "cloze"],
) -> tuple[Any, str, bool]:
    custom = getattr(request.app.state, "study_provider_factory", None)
    if callable(custom):
        return custom(study_format, style)
    return default_provider_factory(study_format, style)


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

def _serialize_source_ref(ref: SourceRef) -> dict[str, Any]:
    return {
        "doc_id": ref.doc_id,
        "doc_version": ref.doc_version,
        "doc_hash": ref.doc_hash,
        "page_number": ref.page_number,
        "chunk_id": ref.chunk_id,
        "start_line": ref.start_line,
        "end_line": ref.end_line,
        "evidence_quote": ref.evidence_quote,
        "verification_status": ref.verification_status,
    }


def _study_error_to_http(code: str, message: str) -> HTTPException:
    if code in ("PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT", "PROVIDER_NOT_CONFIGURED", "PROVIDER_AUTH_FAILED", "PROVIDER_MODEL_NOT_FOUND"):
        status = 503
    elif code == "PROVIDER_RATE_LIMITED":
        status = 429
    elif code in ("SOURCE_CHANGED", "RESOURCE_CHANGED", "ALREADY_SUBMITTED", "RESOURCE_NOT_READY"):
        status = 409
    elif code in ("SESSION_NOT_FOUND",):
        status = 404
    elif code in ("INVALID_REQUEST", "INVALID_SUBMISSION", "INVALID_CONTEXT", "NAVIGATION_BOUNDARY", "CARD_MISMATCH", "UNSAFE_SOURCE_SCOPE", "NO_SOURCES_SELECTED"):
        status = 400
    else:
        status = 422
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _serialize_set_public(
    record: StudySetRecord,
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
                    "source_locators": [
                        {"doc_id": ref.doc_id, "page_number": ref.page_number, "start_line": ref.start_line, "end_line": ref.end_line}
                        for ref in q.source_refs
                    ],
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
                    "source_locators": [
                        {"doc_id": ref.doc_id, "page_number": ref.page_number, "start_line": ref.start_line, "end_line": ref.end_line}
                        for ref in c.source_refs
                    ],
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


def _quiz_practice_view_payload(
    session_state: DraftPracticeSessionState,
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
    session_state: DraftPracticeSessionState,
    view: FlashcardFrontView | FlashcardBackView | None,
    record: StudySetRecord,
) -> dict[str, Any]:
    if view is not None:
        revealed = isinstance(view, FlashcardBackView)
        current_index = view.current_index
        actual_count = view.actual_count
        card_id = view.card_id
        front = view.front
        back = view.back if revealed else None
        refs = [_serialize_source_ref(r) for r in view.source_refs] if revealed else None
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
        refs = [_serialize_source_ref(r) for r in card.source_refs] if revealed else None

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
        "support_status": vr.support_status if vr else ("SUPPORTED" if session_state.is_verified else "REVIEW_REQUIRED"),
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


@router.post("/sets/generate")
def generate_study_set(
    req: GenerateStudySetRequest,
    request: Request,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: InMemoryStudyStore = Depends(get_study_store),
) -> dict[str, Any]:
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

    try:
        provider, engine_name, offline_extractive = resolve_study_provider(request, req.kind, req.style)
        if req.kind == "quiz":
            generated = F2QuizService(provider).generate_quiz(prepared)
            resource = generated.quiz
        else:
            generated = F2FlashcardService(provider).generate_flashcards(prepared)
            resource = generated.deck
    except StudyProviderError as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc
    except (QuizGenerationError, FlashcardGenerationError) as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc

    issues_list = [
        {"code": iss.code, "message": iss.message}
        for iss in generated.issues
    ]
    source_issues_list = [
        {"code": iss.code, "message": iss.message, "doc_id": iss.doc_id}
        for iss in generated.source_issues
    ]

    if generated.status == "ERROR" or resource is None:
        if any("PROVIDER_" in (iss.get("code") or "") for iss in issues_list):
            code = next(iss["code"] for iss in issues_list if "PROVIDER_" in (iss.get("code") or ""))
            msg = next(iss["message"] for iss in issues_list if iss["code"] == code)
            raise _study_error_to_http(code, msg)
        return {
            "status": generated.status,
            "message": generated.message,
            "engine": engine_name,
            "offline_extractive": offline_extractive,
            "generation_issues": issues_list,
            "source_issues": source_issues_list,
            "study_set": None,
        }

    validator = F2StudyValidationService(context.repository)
    receipt = (
        validator.validate_quiz(resource, workspace_id=context.workspace_id, context=context.to_source_context())
        if isinstance(resource, QuizSet)
        else validator.validate_flashcards(resource, workspace_id=context.workspace_id, context=context.to_source_context())
    )

    if any(it.support_status == "REJECTED" for it in receipt.items):
        status: Literal["READY", "PARTIAL", "REVIEW_REQUIRED", "ERROR"] = "REVIEW_REQUIRED"
    elif generated.status == "PARTIAL":
        status = "PARTIAL"
    elif receipt.release_ready:
        status = "READY"
    else:
        status = "REVIEW_REQUIRED"

    set_id = str(uuid4())
    default_title = (
        f"Quiz ({', '.join(selection.selected_doc_ids[:2])})"
        if req.kind == "quiz"
        else f"Flashcards ({', '.join(selection.selected_doc_ids[:2])})"
    )
    record = StudySetRecord(
        set_id=set_id,
        workspace_id=context.workspace_id,
        learner_id=context.learner_id,
        title=(req.title or default_title).strip()[:120],
        kind=req.kind,
        status=status,
        engine=engine_name,
        offline_extractive=offline_extractive,
        config={
            "kind": req.kind,
            "source_ids": list(selection.selected_doc_ids),
            "count": req.count,
            "difficulty": req.difficulty,
            "focus": req.focus,
            "language": req.language,
            "style": req.style,
        },
        source_ids=selection.selected_doc_ids,
        source_snapshot_digest=_snapshot_digest(context.repository, selection.selected_doc_ids),
        resource=resource,
        validation=receipt,
        generation_issues=tuple(issues_list),
        source_issues=tuple(source_issues_list),
    )
    store.save_set(record)
    _persist_set_if_configured(request, record)

    summary_msg = (
        f"Đã tạo {len(receipt.items)}/{req.count} mục theo phần nguồn đủ điều kiện. {receipt.message}"
        if generated.status == "PARTIAL"
        else receipt.message
    )

    return {
        "status": record.status,
        "message": summary_msg,
        "engine": engine_name,
        "offline_extractive": offline_extractive,
        "generation_issues": issues_list,
        "source_issues": source_issues_list,
        "study_set": _serialize_set_public(record, context.repository),
    }


@router.get("/sets")
def list_study_sets(
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: InMemoryStudyStore = Depends(get_study_store),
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
    store: InMemoryStudyStore = Depends(get_study_store),
) -> dict[str, Any]:
    record = store.get_set(set_id, context.workspace_id)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})
    return _serialize_set_public(record, context.repository)


@router.patch("/sets/{set_id}")
def rename_study_set(
    set_id: str,
    req: RenameStudySetRequest,
    request: Request,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: InMemoryStudyStore = Depends(get_study_store),
) -> dict[str, Any]:
    record = store.get_set(set_id, context.workspace_id)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})
    record.title = req.title.strip()
    record.updated_at = _now_iso()
    store.save_set(record)
    _persist_set_if_configured(request, record)
    return _serialize_set_public(record, context.repository)


@router.delete("/sets/{set_id}")
def delete_study_set(
    set_id: str,
    request: Request,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: InMemoryStudyStore = Depends(get_study_store),
) -> dict[str, Any]:
    if not store.delete_set(set_id, context.workspace_id):
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})
    adapter = getattr(request.app.state, "study_persistence", None)
    if adapter is not None and callable(getattr(adapter, "delete_study_set", None)):
        adapter.delete_study_set(context.workspace_id, set_id)
    return {"status": "DELETED", "set_id": set_id}


@router.post("/sets/{set_id}/practice/start")
def start_study_practice(
    set_id: str,
    req: StartPracticeRequest,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: InMemoryStudyStore = Depends(get_study_store),
) -> dict[str, Any]:
    record = store.get_set(set_id, context.workspace_id)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "SET_NOT_FOUND", "message": "Không tìm thấy bộ học trong workspace này."})

    # Verify source digest has not changed since set generation
    current_digest = _snapshot_digest(context.repository, record.source_ids)
    if current_digest != record.source_snapshot_digest:
        raise _study_error_to_http(
            "SOURCE_CHANGED",
            "Tài liệu nguồn đã thay đổi phiên bản/nội dung hoặc bị xóa. Hãy tạo lại bộ học mới.",
        )

    practice_svc = F2PracticeService(context.repository, sessions=store.practice_repo)
    p_ctx = context.to_practice_context()

    # Resume existing session if requested
    if req.session_id:
        existing = store.get_session(req.session_id, context.workspace_id, context.learner_id)
        if existing is not None and existing.set_id == set_id:
            if existing.practice_mode in ("verified_practice", "verified_subset"):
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
                    return _flashcard_view_payload(existing, view, record)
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
                return _flashcard_view_payload(existing, None, record)

    # Fresh practice start: prefer verified full set -> verified subset -> unverified draft review
    draft_svc = F2StudyDraftService(context.repository)
    try:
        review = draft_svc.review(record.resource, context=context.to_source_context())
    except StudyDraftError as exc:
        raise _study_error_to_http(exc.code, str(exc)) from exc

    receipt = review.validation
    if receipt.release_ready:
        try:
            if isinstance(record.resource, QuizSet):
                view = practice_svc.start_quiz(record.resource, context=p_ctx)
                state = DraftPracticeSessionState(
                    session_id=view.session_id,
                    set_id=set_id,
                    workspace_id=context.workspace_id,
                    learner_id=context.learner_id,
                    kind="quiz",
                    practice_mode="verified_practice",
                    is_verified=True,
                    resource=record.resource,
                    resource_digest=receipt.resource_digest,
                    source_snapshot_digest=current_digest,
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
            state = DraftPracticeSessionState(
                session_id=view.session_id,
                set_id=set_id,
                workspace_id=context.workspace_id,
                learner_id=context.learner_id,
                kind="flashcards",
                practice_mode="verified_practice",
                is_verified=True,
                resource=record.resource,
                resource_digest=receipt.resource_digest,
                source_snapshot_digest=current_digest,
            )
            store.save_session(state)
            record.active_session_id = state.session_id
            store.save_set(record)
            return _flashcard_view_payload(state, view, record)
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
                state = DraftPracticeSessionState(
                    session_id=view.session_id,
                    set_id=set_id,
                    workspace_id=context.workspace_id,
                    learner_id=context.learner_id,
                    kind="quiz",
                    practice_mode="verified_subset",
                    is_verified=True,
                    resource=subset,
                    resource_digest=subset_receipt.resource_digest,
                    source_snapshot_digest=current_digest,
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
            state = DraftPracticeSessionState(
                session_id=view.session_id,
                set_id=set_id,
                workspace_id=context.workspace_id,
                learner_id=context.learner_id,
                kind="flashcards",
                practice_mode="verified_subset",
                is_verified=True,
                resource=subset,
                resource_digest=subset_receipt.resource_digest,
                source_snapshot_digest=current_digest,
            )
            store.save_session(state)
            record.active_session_id = state.session_id
            store.save_set(record)
            return _flashcard_view_payload(state, view, record)
        except (StudyDraftError, PracticeError) as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

    # No verified items (or caller requested full unverified draft review)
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

    state = DraftPracticeSessionState(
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
    return _flashcard_view_payload(state, None, record)


@router.post("/practice/{session_id}/submit")
def submit_quiz_practice(
    session_id: str,
    req: SubmitQuizPracticeRequest,
    request: Request,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: InMemoryStudyStore = Depends(get_study_store),
) -> dict[str, Any]:
    session = store.get_session(session_id, context.workspace_id, context.learner_id)
    if session is None or session.kind != "quiz":
        raise _study_error_to_http("SESSION_NOT_FOUND", "Không tìm thấy phiên làm quiz trong phạm vi của bạn.")

    record = store.get_set(session.set_id, context.workspace_id)
    if record is None:
        raise _study_error_to_http("SESSION_NOT_FOUND", "Bộ học của phiên không còn tồn tại.")

    current_digest = _snapshot_digest(context.repository, record.source_ids)
    if current_digest != session.source_snapshot_digest:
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

    practice_svc = F2PracticeService(context.repository, sessions=store.practice_repo)
    p_ctx = context.to_practice_context()

    if session.practice_mode in ("verified_practice", "verified_subset"):
        try:
            result = practice_svc.submit_quiz(session_id, submission, context=p_ctx)
        except PracticeError as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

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
                    "source_refs": [_serialize_source_ref(r) for r in it.source_refs],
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
                    "source_refs": [_serialize_source_ref(r) for r in it.source_refs],
                }
                for it in preview.result.items
            ],
        }
        session = replace(session, submission=canonical)

    updated_session = replace(session, last_result=payload, updated_at=_now_iso())
    store.save_session(updated_session)
    record.last_score_percent = float(payload["score_percent"])
    record.last_result = payload
    record.updated_at = _now_iso()
    store.save_set(record)
    _persist_set_if_configured(request, record)
    return payload


@router.post("/practice/{session_id}/flashcard")
def flashcard_practice_action(
    session_id: str,
    req: FlashcardActionRequest,
    request: Request,
    context: StudyRuntimeContext = Depends(resolve_study_context),
    store: InMemoryStudyStore = Depends(get_study_store),
) -> dict[str, Any]:
    session = store.get_session(session_id, context.workspace_id, context.learner_id)
    if session is None or session.kind != "flashcards":
        raise _study_error_to_http("SESSION_NOT_FOUND", "Không tìm thấy phiên flashcard trong phạm vi của bạn.")

    record = store.get_set(session.set_id, context.workspace_id)
    if record is None:
        raise _study_error_to_http("SESSION_NOT_FOUND", "Bộ thẻ của phiên không còn tồn tại.")

    current_digest = _snapshot_digest(context.repository, record.source_ids)
    if current_digest != session.source_snapshot_digest:
        raise _study_error_to_http("SOURCE_CHANGED", "Tài liệu nguồn đã thay đổi sau khi mở bộ thẻ. Hãy tạo lại bộ thẻ.")

    practice_svc = F2PracticeService(context.repository, sessions=store.practice_repo)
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
        _persist_set_if_configured(request, record)

        if session.practice_mode in ("verified_practice", "verified_subset"):
            try:
                view = practice_svc.get_flashcard(session_id, context=p_ctx)
                return _flashcard_view_payload(session, view, record)
            except PracticeError as exc:
                raise _study_error_to_http(exc.code, str(exc)) from exc
        return _flashcard_view_payload(session, None, record)

    if session.practice_mode in ("verified_practice", "verified_subset"):
        try:
            if req.action == "flip":
                view = practice_svc.flip_flashcard(session_id, card_id=req.card_id, context=p_ctx)
            else:
                direction = "next" if req.action == "next" else "previous"
                view = practice_svc.move_flashcard(session_id, direction, card_id=req.card_id, context=p_ctx)
            return _flashcard_view_payload(session, view, record)
        except PracticeError as exc:
            raise _study_error_to_http(exc.code, str(exc)) from exc

    # Unverified draft mode flashcard navigation/flip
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
    return _flashcard_view_payload(updated, None, record)
