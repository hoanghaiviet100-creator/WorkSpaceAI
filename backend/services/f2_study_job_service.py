"""
Application service orchestrating F2 Study generation (both synchronous dev/CI
fallback and asynchronous RQ worker execution with SQLite lease fencing).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Callable, Literal
from uuid import uuid4

from pydantic import ValidationError

from backend.core.f2_study_schemas import (
    FlashcardDeck,
    QuizSet,
    StudyFormat,
    StudySourceSelection,
)
from backend.core.config import settings
from backend.providers import llm_provider
from backend.providers.f2_flashcard_provider import DeterministicFlashcardProvider
from backend.providers.f2_gemini_provider import GeminiStudyProvider
from backend.providers.f2_quiz_provider import DeterministicQuizProvider
from backend.providers.f2_source_content_provider import SourceContentProvider
from backend.providers.f2_study_provider import OllamaStudyProvider, StudyProviderError
from backend.providers.study_queue import (
    StudyQueueProtocol,
    StudyQueueUnavailableError,
    get_default_study_queue,
)
from backend.repositories.account_repository import workspace_directory
from backend.repositories.library_repository import Library
from backend.repositories.study_repository import (
    SQLiteStudyRepository,
    StudyJobData,
    StudySetData,
    StudyStoreProtocol,
)
from backend.repositories.workspace_repository import WorkspaceRepository
from backend.services.f2_flashcard_service import (
    F2FlashcardService,
    FlashcardGenerationError,
)
from backend.services.f2_quiz_service import F2QuizService, QuizGenerationError
from backend.services.f2_source_service import (
    F2SourceService,
    PreparedStudySources,
    SourceAccessContext,
    SourcePreparationError,
)
from backend.services.f2_study_validation_service import F2StudyValidationService

logger = logging.getLogger(__name__)

ProviderFactory = Callable[
    [Literal["quiz", "flashcards"], Literal["learning", "cloze"]],
    tuple[Any, str, bool],
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def snapshot_digest(repo: WorkspaceRepository, doc_ids: tuple[str, ...]) -> str:
    """Computes canonical SHA-256 digest of selected document versions/hashes."""
    return Library.compute_metadata_digest(repo.documents, doc_ids)


def canonical_request_payload_hash(
    *,
    kind: Literal["quiz", "flashcards"],
    source_ids: tuple[str, ...] | list[str],
    count: int,
    difficulty: str,
    focus: str,
    language: str,
    style: str,
    title: str | None,
) -> str:
    """Stable SHA-256 hash over normalized F2 generation parameters."""
    clean_title = title.strip()[:120] if isinstance(title, str) and title.strip() else None
    payload = {
        "kind": kind,
        "source_ids": list(source_ids),
        "count": int(count),
        "difficulty": difficulty,
        "focus": focus,
        "language": language,
        "style": style,
        "title": clean_title,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_default_study_provider(
    study_format: Literal["quiz", "flashcards"],
    style: Literal["learning", "cloze"],
) -> tuple[Any, str, bool]:
    """
    Builds the active F2 generator strictly from `settings.llm_provider`.
    Uses `settings.ollama_study_timeout_seconds` (420s staging default).
    """
    mode = llm_provider.active_provider_mode()
    if mode == "ollama":
        effective_model = llm_provider.get_effective_ollama_model()
        adapter = OllamaStudyProvider(
            base_url=settings.ollama_base_url,
            model=effective_model,
            timeout_seconds=settings.ollama_study_timeout_seconds,
            num_ctx=max(settings.ollama_num_ctx, 6144),
            keep_alive=settings.ollama_keep_alive,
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


@dataclass(frozen=True)
class StudyGenerationOutcome:
    status: str
    message: str
    engine: str
    offline_extractive: bool
    generation_issues: tuple[dict[str, Any], ...]
    source_issues: tuple[dict[str, Any], ...]
    record: StudySetData | None


def generate_and_validate_study_set(
    *,
    workspace_id: str,
    learner_id: str,
    repository: WorkspaceRepository,
    prepared: PreparedStudySources,
    provider_factory: ProviderFactory,
    kind: Literal["quiz", "flashcards"],
    count: int,
    difficulty: Literal["foundation", "standard", "challenge"],
    focus: Literal["balanced", "definitions", "applications", "weak"],
    language: Literal["vi", "en"],
    style: Literal["learning", "cloze"],
    title: str | None,
    source_snapshot_digest: str | None = None,
) -> StudyGenerationOutcome:
    """Shared generation + ground-truth citation validation helper (sync & worker)."""
    provider, engine_name, offline_extractive = provider_factory(kind, style)
    if kind == "quiz":
        generated = F2QuizService(provider).generate_quiz(prepared)
        resource = generated.quiz
    else:
        generated = F2FlashcardService(provider).generate_flashcards(prepared)
        resource = generated.deck

    issues_tuple = tuple({"code": iss.code, "message": iss.message} for iss in generated.issues)
    source_issues_tuple = tuple(
        {"code": iss.code, "message": iss.message, "doc_id": iss.doc_id}
        for iss in generated.source_issues
    )

    if generated.status == "ERROR" or resource is None:
        return StudyGenerationOutcome(
            status=generated.status,
            message=generated.message,
            engine=engine_name,
            offline_extractive=offline_extractive,
            generation_issues=issues_tuple,
            source_issues=source_issues_tuple,
            record=None,
        )

    source_ctx = SourceAccessContext(workspace_id, frozenset(repository.documents.keys()))
    validator = F2StudyValidationService(repository)
    receipt = (
        validator.validate_quiz(resource, workspace_id=workspace_id, context=source_ctx)
        if isinstance(resource, QuizSet)
        else validator.validate_flashcards(resource, workspace_id=workspace_id, context=source_ctx)
    )

    if any(it.support_status == "REJECTED" for it in receipt.items):
        status: Literal["READY", "PARTIAL", "REVIEW_REQUIRED", "ERROR"] = "REVIEW_REQUIRED"
    elif generated.status == "PARTIAL":
        status = "PARTIAL"
    elif receipt.release_ready:
        status = "READY"
    else:
        status = "REVIEW_REQUIRED"

    selection = prepared.selection
    names = [
        repository.documents[doc_id].doc_name
        for doc_id in selection.selected_doc_ids[:2]
        if doc_id in repository.documents
    ]
    kind_title = "Quiz" if kind == "quiz" else "Flashcards"
    default_title = f"{kind_title} ({', '.join(names)})" if names else kind_title
    clean_title = (title or default_title).strip()[:120]

    record = StudySetData(
        set_id=str(uuid4()),
        workspace_id=workspace_id,
        learner_id=learner_id,
        title=clean_title,
        kind=kind,
        status=status,
        engine=engine_name,
        offline_extractive=offline_extractive,
        config={
            "kind": kind,
            "source_ids": list(selection.selected_doc_ids),
            "count": count,
            "difficulty": difficulty,
            "focus": focus,
            "language": language,
            "style": style,
        },
        source_ids=selection.selected_doc_ids,
        source_snapshot_digest=(
            source_snapshot_digest
            if source_snapshot_digest is not None
            else snapshot_digest(repository, selection.selected_doc_ids)
        ),
        resource=resource,
        validation=receipt,
        generation_issues=issues_tuple,
        source_issues=source_issues_tuple,
    )
    summary_msg = (
        f"Đã tạo {len(receipt.items)}/{count} mục theo phần nguồn đủ điều kiện. {receipt.message}"
        if generated.status == "PARTIAL"
        else receipt.message
    )
    return StudyGenerationOutcome(
        status=record.status,
        message=summary_msg,
        engine=engine_name,
        offline_extractive=offline_extractive,
        generation_issues=issues_tuple,
        source_issues=source_issues_tuple,
        record=record,
    )


def execute_study_job(
    workspace_id: str,
    job_id: str,
    *,
    store: StudyStoreProtocol | None = None,
    library_dir: Path | None = None,
    provider_factory: ProviderFactory | None = None,
    lease_seconds: int | None = None,
) -> StudyJobData | None:
    """
    Claims a `PENDING` Study job, generates + validates against the workspace snapshot,
    and commits atomically inside a `library.sqlite` -> `study.sqlite` transaction fence.
    """
    ws_dir = library_dir or workspace_directory(workspace_id)
    job_store: StudyStoreProtocol = store or SQLiteStudyRepository(ws_dir / "study.sqlite")
    lease = lease_seconds if lease_seconds is not None else settings.study_job_lease_seconds

    job = job_store.claim_job(job_id, lease_seconds=lease)
    if job is None:
        logger.info("Study job %s in workspace %s skipped (not PENDING).", job_id, workspace_id)
        return None
    attempt_token = job.attempt_token or ""

    def _fail(code: str, message: str) -> StudyJobData | None:
        job_store.fail_job(job.job_id, attempt_token, error_code=code, error_message=message)
        return job_store.get_job(job.job_id, workspace_id, job.learner_id)

    try:
        lib = Library(ws_dir)
        repo = lib.snapshot()
        all_present = all(doc_id in repo.documents for doc_id in job.source_ids)
        initial_digest = snapshot_digest(repo, job.source_ids)
        if not all_present or initial_digest != job.source_snapshot_digest:
            return _fail(
                "SOURCE_CHANGED",
                "Tài liệu nguồn trong workspace đã thay đổi trước khi tạo bộ học.",
            )

        cfg = job.config
        selection = StudySourceSelection(
            selected_doc_ids=list(job.source_ids),
            study_format=StudyFormat(job.kind),
            requested_count=int(cfg.get("count", 6)),
        )
        prepared = F2SourceService(repo).prepare_sources(
            selection,
            context=SourceAccessContext(workspace_id, frozenset(repo.documents.keys())),
        )
        outcome = generate_and_validate_study_set(
            workspace_id=workspace_id,
            learner_id=job.learner_id,
            repository=repo,
            prepared=prepared,
            provider_factory=provider_factory or build_default_study_provider,
            kind=job.kind,
            count=int(cfg.get("count", 6)),
            difficulty=cfg.get("difficulty", "standard"),
            focus=cfg.get("focus", "balanced"),
            language=cfg.get("language", "vi"),
            style=cfg.get("style", "learning"),
            title=job.title,
            source_snapshot_digest=job.source_snapshot_digest,
        )
    except StudyProviderError as exc:
        return _fail(exc.code, str(exc))
    except (QuizGenerationError, FlashcardGenerationError, SourcePreparationError) as exc:
        return _fail(exc.code, str(exc))
    except (ValidationError, ValueError) as exc:
        return _fail("INVALID_REQUEST", str(exc))
    except Exception as exc:  # pragma: no cover - defensive worker guard
        logger.exception("Unexpected Study worker error for job %s", job_id)
        return _fail("WORKER_ERROR", f"Lỗi xử lý tác vụ học tập: {exc}")

    if outcome.record is None:
        provider_code = next(
            (
                str(iss.get("code"))
                for iss in outcome.generation_issues
                if "PROVIDER_" in str(iss.get("code") or "")
            ),
            None,
        )
        if provider_code:
            msg = next(
                str(iss.get("message") or outcome.message)
                for iss in outcome.generation_issues
                if iss.get("code") == provider_code
            )
            return _fail(provider_code, msg)
        err_code = str(
            (outcome.generation_issues[0].get("code") if outcome.generation_issues else None)
            or (outcome.source_issues[0].get("code") if outcome.source_issues else None)
            or "GENERATION_FAILED"
        )
        return _fail(err_code, outcome.message)

    source_changed = False
    committed = False
    with lib.hold_source_fence(job.source_ids) as (fence_present, fence_digest):
        if not fence_present or fence_digest != job.source_snapshot_digest:
            source_changed = True
        else:
            committed = job_store.complete_job_and_save_set(
                job.job_id,
                attempt_token,
                outcome.record,
            )

    if source_changed:
        return _fail(
            "SOURCE_CHANGED",
            "Tài liệu nguồn trong workspace đã thay đổi trong lúc tạo; kết quả cũ đã bị hủy.",
        )
    if not committed:
        logger.warning(
            "Study job %s commit skipped due to stale attempt_token fence (%s).",
            job.job_id,
            attempt_token,
        )
    return job_store.get_job(job.job_id, workspace_id, job.learner_id)


def reconcile_study_jobs(
    *,
    workspace_root: Path | None = None,
    queue: StudyQueueProtocol | None = None,
    now_iso: str | None = None,
) -> dict[str, int]:
    """
    Sweeps workspace `study.sqlite` databases, reclaims expired `PROCESSING` jobs
    back to `PENDING`, and idempotently re-enqueues all `PENDING` jobs into RQ.
    """
    active_queue = queue or get_default_study_queue()
    if not active_queue.is_enabled():
        return {"workspaces_scanned": 0, "requeued_jobs": 0, "failed_enqueue": 0}

    root = workspace_root or (Path(settings.sqlite_db_path).resolve().parent / "workspace-data")
    if not root.exists():
        return {"workspaces_scanned": 0, "requeued_jobs": 0, "failed_enqueue": 0}

    scanned = 0
    requeued = 0
    failed = 0
    for db_path in sorted(root.glob("*/study.sqlite")):
        scanned += 1
        store = SQLiteStudyRepository(db_path)
        pending_jobs = store.reclaim_and_find_pending_jobs(now_iso=now_iso)
        for job in pending_jobs:
            try:
                active_queue.enqueue_study_job(job.workspace_id, job.job_id)
                requeued += 1
            except StudyQueueUnavailableError as exc:
                failed += 1
                logger.warning(
                    "Reconciler failed to enqueue job %s (workspace=%s): %s",
                    job.job_id,
                    job.workspace_id,
                    exc,
                )
    return {
        "workspaces_scanned": scanned,
        "requeued_jobs": requeued,
        "failed_enqueue": failed,
    }


def make_new_study_job(
    *,
    workspace_id: str,
    learner_id: str,
    kind: Literal["quiz", "flashcards"],
    title: str | None,
    config: dict[str, Any],
    request_payload_hash: str,
    idempotency_key: str,
    source_ids: tuple[str, ...],
    source_snapshot_digest: str,
) -> StudyJobData:
    now = _now_iso()
    return StudyJobData(
        job_id=str(uuid4()),
        workspace_id=workspace_id,
        learner_id=learner_id,
        kind=kind,
        title=title.strip()[:120] if isinstance(title, str) and title.strip() else None,
        config=config,
        request_payload_hash=request_payload_hash,
        idempotency_key=idempotency_key,
        source_ids=source_ids,
        source_snapshot_digest=source_snapshot_digest,
        status="PENDING",
        set_id=None,
        attempt_token=None,
        lease_expires_at=None,
        error_code=None,
        error_message=None,
        created_at=now,
        updated_at=now,
    )
