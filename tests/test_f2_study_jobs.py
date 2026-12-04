"""Acceptance tests for PR #1: durable SQLite `study_jobs`, idempotency, worker lease fencing, and source fence."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.api.f2_study_routes import resolve_study_context
from backend.core.config import settings
from backend.main import app as main_app
from backend.providers.f2_quiz_provider import DeterministicQuizProvider
from backend.providers.study_queue import StudyQueueUnavailableError
from backend.repositories.account_repository import workspace_directory
from backend.repositories.library_repository import Library
from backend.repositories.study_repository import SQLiteStudyRepository
from backend.services.f2_study_job_service import execute_study_job, reconcile_study_jobs
from f2_learning_samples import FIXTURES


class FakeStudyQueue:
    """In-memory RQ queue fake preserving deterministic idempotent enqueue behavior."""

    def __init__(self, *, enabled: bool = True, healthy: bool = True, workers: int = 1) -> None:
        self.enabled = enabled
        self.healthy = healthy
        self.workers = workers
        self.fail_on_enqueue = False
        self.enqueued: list[tuple[str, str]] = []
        self.enqueue_attempts: dict[str, int] = {}

    def is_enabled(self) -> bool:
        return self.enabled

    def is_healthy(self) -> bool:
        return self.enabled and self.healthy

    def health(self) -> dict[str, object]:
        if not self.enabled:
            return {
                "mode": "sync_disabled",
                "redis_ok": False,
                "worker_alive": False,
                "active_workers": 0,
                "queued_jobs": 0,
            }
        return {
            "mode": "rq_redis",
            "redis_ok": self.healthy,
            "worker_alive": self.healthy and self.workers > 0,
            "active_workers": self.workers if self.healthy else 0,
            "queued_jobs": len(self.enqueued) if self.healthy else 0,
        }

    def enqueue_study_job(self, workspace_id: str, job_id: str) -> str:
        if self.fail_on_enqueue or not self.is_healthy():
            raise StudyQueueUnavailableError("Fake Redis enqueue failure.")
        self.enqueue_attempts[job_id] = self.enqueue_attempts.get(job_id, 0) + 1
        pair = (workspace_id, job_id)
        if pair not in self.enqueued:
            self.enqueued.append(pair)
        return f"study:{workspace_id}:{job_id}"


def _setup_user_workspace(client: TestClient, email: str) -> tuple[dict[str, str], str]:
    reg = client.post(
        "/api/auth/register",
        json={"name": email.split("@")[0], "email": email, "password": "secure-test-password-123"},
    )
    assert reg.status_code == 201, reg.text
    auth = {"Authorization": "Bearer " + reg.json()["token"]}
    ws_id = str(uuid4())
    ws = client.post("/api/workspaces", headers=auth, json={"id": ws_id, "name": "Async Study WS"})
    assert ws.status_code == 201, ws.text
    return {**auth, "X-Workspace-ID": ws_id}, ws_id


def _upload_concepts_pdf(client: TestClient, headers: dict[str, str]) -> dict[str, object]:
    pdf_bytes = (FIXTURES / "concepts.pdf").read_bytes()
    res = client.post(
        "/api/documents/upload",
        headers=headers,
        files={"file": ("concepts.pdf", pdf_bytes)},
    )
    assert res.status_code in (200, 201), res.text
    return res.json()["document"]


def test_study_jobs_learner_and_workspace_isolation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")

    fake_queue = FakeStudyQueue(enabled=True, healthy=True, workers=1)
    main_app.state.study_queue = fake_queue
    try:
        client = TestClient(main_app)
        alice, alice_ws = _setup_user_workspace(client, "alice-jobs@example.org")
        bob, _bob_ws = _setup_user_workspace(client, "bob-jobs@example.org")
        doc_alice = _upload_concepts_pdf(client, alice)

        gen = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "alice-click-1"},
            json={"kind": "quiz", "source_ids": [doc_alice["doc_id"]], "count": 3},
        )
        assert gen.status_code == 202, gen.text
        job_id = gen.json()["job_id"]
        assert "attempt_token" not in gen.json()["job"]

        # Alice sees her own job
        alice_jobs = client.get("/api/study/jobs", headers=alice)
        assert alice_jobs.status_code == 200
        assert [j["job_id"] for j in alice_jobs.json()["jobs"]] == [job_id]
        assert "attempt_token" not in alice_jobs.json()["jobs"][0]

        # Bob in his workspace sees no jobs and receives 404 for Alice's job_id
        assert client.get("/api/study/jobs", headers=bob).json()["jobs"] == []
        assert client.get(f"/api/study/jobs/{job_id}", headers=bob).status_code == 404

        # Bob sending Alice's X-Workspace-ID is also rejected with 404
        assert client.get(
            f"/api/study/jobs/{job_id}",
            headers={"Authorization": bob["Authorization"], "X-Workspace-ID": alice_ws},
        ).status_code == 404

        # Same workspace, different learner_id must also remain isolated (404 + empty list)
        orig_ctx = main_app.dependency_overrides.get(resolve_study_context)

        def other_learner_ctx():
            from backend.api.f2_study_routes import StudyRuntimeContext

            repo = Library(workspace_directory(alice_ws)).snapshot()
            return StudyRuntimeContext(
                workspace_id=alice_ws,
                learner_id="learner-other",
                allowed_doc_ids=frozenset(repo.documents.keys()),
                repository=repo,
            )

        main_app.dependency_overrides[resolve_study_context] = other_learner_ctx
        try:
            assert client.get("/api/study/jobs", headers=alice).json()["jobs"] == []
            assert client.get(f"/api/study/jobs/{job_id}", headers=alice).status_code == 404
        finally:
            if orig_ctx is not None:
                main_app.dependency_overrides[resolve_study_context] = orig_ctx
            else:
                main_app.dependency_overrides.pop(resolve_study_context, None)
    finally:
        if hasattr(main_app.state, "study_queue"):
            delattr(main_app.state, "study_queue")


def test_crash_before_enqueue_reconciler_idempotently_completes_one_job_and_set(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")

    fake_queue = FakeStudyQueue(enabled=True, healthy=True, workers=1)
    fake_queue.fail_on_enqueue = True
    main_app.state.study_queue = fake_queue
    try:
        client = TestClient(main_app)
        alice, alice_ws = _setup_user_workspace(client, "alice-crash@example.org")
        doc_alice = _upload_concepts_pdf(client, alice)

        # Simulated failure/crash between SQLite PENDING commit and Redis enqueue
        gen = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "crash-key-1"},
            json={"kind": "quiz", "source_ids": [doc_alice["doc_id"]], "count": 3},
        )
        assert gen.status_code == 202, gen.text
        job_id = gen.json()["job_id"]
        assert fake_queue.enqueued == []

        # Queue comes back up; run reconciler TWICE
        fake_queue.fail_on_enqueue = False
        ws_root = tmp_path / "workspace-data"
        first_sweep = reconcile_study_jobs(workspace_root=ws_root, queue=fake_queue)
        second_sweep = reconcile_study_jobs(workspace_root=ws_root, queue=fake_queue)
        assert first_sweep["requeued_jobs"] == 1
        assert second_sweep["requeued_jobs"] == 1
        # Fake queue deduplicates identical (workspace_id, job_id) pair just like RQ job_id
        assert fake_queue.enqueued == [(alice_ws, job_id)]

        # Worker executes each unique enqueued job once
        for ws_id, q_job_id in list(fake_queue.enqueued):
            execute_study_job(ws_id, q_job_id, library_dir=workspace_directory(ws_id))

        store = SQLiteStudyRepository(workspace_directory(alice_ws) / "study.sqlite")
        sets = store.list_sets(alice_ws)
        detail = client.get(f"/api/study/jobs/{job_id}", headers=alice)
        assert detail.status_code == 200
        assert detail.json()["job"]["status"] == "DONE"
        assert len(sets) == 1
        assert detail.json()["job"]["set_id"] == sets[0].set_id

        # Subsequent reconciler run finds zero remaining work
        third_sweep = reconcile_study_jobs(workspace_root=ws_root, queue=fake_queue)
        assert third_sweep["requeued_jobs"] == 0
    finally:
        if hasattr(main_app.state, "study_queue"):
            delattr(main_app.state, "study_queue")


def test_idempotency_retry_after_done_conflict_409_and_active_coalescing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")

    fake_queue = FakeStudyQueue(enabled=True, healthy=True, workers=1)
    main_app.state.study_queue = fake_queue
    try:
        client = TestClient(main_app)
        alice, alice_ws = _setup_user_workspace(client, "alice-idemp@example.org")
        doc_alice = _upload_concepts_pdf(client, alice)

        base_payload = {"kind": "quiz", "source_ids": [doc_alice["doc_id"]], "count": 3}
        r1 = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "click-same"},
            json=base_payload,
        )
        assert r1.status_code == 202
        job1_id = r1.json()["job_id"]

        # Complete job 1 before retrying same click
        execute_study_job(alice_ws, job1_id, library_dir=workspace_directory(alice_ws))

        # Dropped response retry with same Idempotency-Key returns same job_id, set_id, and study_set
        r1_retry = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "click-same"},
            json=base_payload,
        )
        assert r1_retry.status_code == 202
        assert r1_retry.json()["job_id"] == job1_id
        assert r1_retry.json()["status"] == "DONE"
        assert r1_retry.json()["set_id"] is not None
        assert r1_retry.json()["study_set"]["set_id"] == r1_retry.json()["set_id"]
        assert fake_queue.enqueue_attempts[job1_id] == 1

        # Reusing same Idempotency-Key with different payload -> 409 Conflict
        conflict = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "click-same"},
            json={**base_payload, "count": 5},
        )
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"

        # New Idempotency-Key after DONE starts a fresh job
        r2 = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "click-fresh"},
            json=base_payload,
        )
        assert r2.status_code == 202
        job2_id = r2.json()["job_id"]
        assert job2_id != job1_id

        # While job2 is still PENDING, equivalent request with a different key coalesces to job2
        r2_equiv = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "click-double-press"},
            json=base_payload,
        )
        assert r2_equiv.status_code == 202
        assert r2_equiv.json()["job_id"] == job2_id
        assert fake_queue.enqueue_attempts[job2_id] == 1
    finally:
        if hasattr(main_app.state, "study_queue"):
            delattr(main_app.state, "study_queue")


def test_stale_worker_attempt_token_fenced_after_lease_reclaim(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")

    fake_queue = FakeStudyQueue(enabled=True, healthy=True, workers=1)
    main_app.state.study_queue = fake_queue
    try:
        client = TestClient(main_app)
        alice, alice_ws = _setup_user_workspace(client, "alice-fence@example.org")
        doc_alice = _upload_concepts_pdf(client, alice)

        gen = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "fence-click"},
            json={"kind": "quiz", "source_ids": [doc_alice["doc_id"]], "count": 3},
        )
        assert gen.status_code == 202
        job_id = gen.json()["job_id"]

        ws_dir = workspace_directory(alice_ws)
        store = SQLiteStudyRepository(ws_dir / "study.sqlite")

        # Worker 1 claims the job with a short lease
        attempt1 = store.claim_job(job_id, lease_seconds=5)
        assert attempt1 is not None and attempt1.attempt_token

        # Lease expires -> reconciler reclaims job back to PENDING
        future_iso = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
        pending = store.reclaim_and_find_pending_jobs(now_iso=future_iso)
        assert [j.job_id for j in pending] == [job_id]

        # Worker 2 claims the reclaimed job with a fresh attempt_token
        attempt2 = store.claim_job(job_id, lease_seconds=300)
        assert attempt2 is not None
        assert attempt2.attempt_token != attempt1.attempt_token

        # Build candidate StudySetData records via real generator/validator
        from backend.core.f2_study_schemas import StudyFormat, StudySourceSelection
        from backend.services.f2_source_service import F2SourceService, SourceAccessContext
        from backend.services.f2_study_job_service import (
            build_default_study_provider,
            generate_and_validate_study_set,
        )

        repo = Library(ws_dir).snapshot()
        selection = StudySourceSelection(
            selected_doc_ids=[doc_alice["doc_id"]],
            study_format=StudyFormat.QUIZ,
            requested_count=3,
        )
        prepared = F2SourceService(repo).prepare_sources(
            selection,
            context=SourceAccessContext(alice_ws, frozenset(repo.documents.keys())),
        )
        stale_outcome = generate_and_validate_study_set(
            workspace_id=alice_ws,
            learner_id=attempt1.learner_id,
            repository=repo,
            prepared=prepared,
            provider_factory=build_default_study_provider,
            kind="quiz",
            count=3,
            difficulty="standard",
            focus="balanced",
            language="vi",
            style="learning",
            title="Stale Worker Set",
            source_snapshot_digest=attempt1.source_snapshot_digest,
        )
        fresh_outcome = generate_and_validate_study_set(
            workspace_id=alice_ws,
            learner_id=attempt2.learner_id,
            repository=repo,
            prepared=prepared,
            provider_factory=build_default_study_provider,
            kind="quiz",
            count=3,
            difficulty="standard",
            focus="balanced",
            language="vi",
            style="learning",
            title="Fresh Worker Set",
            source_snapshot_digest=attempt2.source_snapshot_digest,
        )
        assert stale_outcome.record is not None and fresh_outcome.record is not None

        # Stale worker 1 finishes late: both complete and fail MUST be rejected cleanly
        assert (
            store.complete_job_and_save_set(
                job_id, attempt1.attempt_token, stale_outcome.record
            )
            is False
        )
        assert (
            store.fail_job(
                job_id,
                attempt1.attempt_token,
                error_code="PROVIDER_TIMEOUT",
                error_message="Late failure from fenced worker",
            )
            is False
        )
        assert store.list_sets(alice_ws) == []

        # Active worker 2 succeeds with its valid attempt_token
        assert (
            store.complete_job_and_save_set(
                job_id, attempt2.attempt_token, fresh_outcome.record
            )
            is True
        )
        sets = store.list_sets(alice_ws)
        assert len(sets) == 1
        assert sets[0].set_id == fresh_outcome.record.set_id
        assert sets[0].title == "Fresh Worker Set"
    finally:
        if hasattr(main_app.state, "study_queue"):
            delattr(main_app.state, "study_queue")


def test_source_changed_mid_generation_triggers_fence_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")

    fake_queue = FakeStudyQueue(enabled=True, healthy=True, workers=1)
    main_app.state.study_queue = fake_queue
    try:
        client = TestClient(main_app)
        alice, alice_ws = _setup_user_workspace(client, "alice-fence-src@example.org")
        doc_alice = _upload_concepts_pdf(client, alice)
        doc_id = str(doc_alice["doc_id"])

        ws_dir = workspace_directory(alice_ws)
        lib = Library(ws_dir)
        repo_snap = lib.snapshot()
        from backend.services.f2_study_job_service import snapshot_digest

        assert snapshot_digest(repo_snap, (doc_id,)) == lib.compute_metadata_digest(
            repo_snap.documents, (doc_id,)
        )

        gen = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "src-change-click"},
            json={"kind": "quiz", "source_ids": [doc_id], "count": 3},
        )
        assert gen.status_code == 202
        job_id = gen.json()["job_id"]

        def mutating_provider_factory(study_format, style):
            # Simulate document deletion/replacement in library.sqlite while LLM generates
            with lib.edit() as docs_svc:
                docs_svc.repository.documents.pop(doc_id, None)
            return DeterministicQuizProvider(), "mock", False

        final_job = execute_study_job(
            alice_ws,
            job_id,
            library_dir=ws_dir,
            provider_factory=mutating_provider_factory,
        )
        assert final_job is not None
        assert final_job.status == "FAILED"
        assert final_job.error_code == "SOURCE_CHANGED"
        assert final_job.set_id is None

        store = SQLiteStudyRepository(ws_dir / "study.sqlite")
        assert store.list_sets(alice_ws) == []

        status_res = client.get(f"/api/study/jobs/{job_id}", headers=alice)
        assert status_res.status_code == 200
        assert status_res.json()["job"]["status"] == "FAILED"
        assert status_res.json()["job"]["error_code"] == "SOURCE_CHANGED"
        assert status_res.json()["study_set"] is None
    finally:
        if hasattr(main_app.state, "study_queue"):
            delattr(main_app.state, "study_queue")


def test_study_health_distinguishes_redis_and_worker_and_returns_503_when_down(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")

    client = TestClient(main_app)
    alice, _ = _setup_user_workspace(client, "alice-health@example.org")
    doc_alice = _upload_concepts_pdf(client, alice)

    try:
        # 1. Redis up, worker stopped -> degraded with redis_ok=True, worker_alive=False
        main_app.state.study_queue = FakeStudyQueue(enabled=True, healthy=True, workers=0)
        h_no_worker = client.get("/api/study/health")
        assert h_no_worker.status_code == 200
        assert h_no_worker.json()["status"] == "degraded"
        assert h_no_worker.json()["redis_ok"] is True
        assert h_no_worker.json()["worker_alive"] is False

        # 2. Redis up + worker alive -> ok
        main_app.state.study_queue = FakeStudyQueue(enabled=True, healthy=True, workers=1)
        h_ok = client.get("/api/study/health")
        assert h_ok.status_code == 200
        assert h_ok.json()["status"] == "ok"
        assert h_ok.json()["worker_alive"] is True

        # 3. Redis down -> degraded + 503 for new async Study requests (no dead PENDING written)
        main_app.state.study_queue = FakeStudyQueue(enabled=True, healthy=False, workers=0)
        h_down = client.get("/api/study/health")
        assert h_down.status_code == 200
        assert h_down.json()["status"] == "degraded"
        assert h_down.json()["redis_ok"] is False

        res_503 = client.post(
            "/api/study/sets/generate",
            headers={**alice, "Idempotency-Key": "redis-down-click"},
            json={"kind": "quiz", "source_ids": [doc_alice["doc_id"]], "count": 3},
        )
        assert res_503.status_code == 503
        assert res_503.json()["detail"]["code"] == "STUDY_QUEUE_UNAVAILABLE"

        # Runtime endpoint also includes study_queue visibility
        rt = client.get("/api/runtime")
        assert rt.status_code == 200
        assert "study_queue" in rt.json()
    finally:
        if hasattr(main_app.state, "study_queue"):
            delattr(main_app.state, "study_queue")


def test_rq_study_queue_idempotent_enqueue_and_health(monkeypatch):
    from backend.providers import study_queue as sq_mod

    fake_conn = object()

    class _DummyConn:
        def __init__(self, ping_ok=True):
            self.ping_ok = ping_ok

        def ping(self):
            return self.ping_ok

    class _DummyJob:
        def __init__(self, status: str):
            self.status = status
            self.deleted = False

        def get_status(self, refresh=True):
            return self.status

        def delete(self, remove_from_queue=True):
            self.deleted = True

    class _DummyQueue:
        instances = []

        def __init__(self, name, connection=None):
            self.name = name
            self.connection = connection
            self.enqueued = []
            _DummyQueue.instances.append(self)

        def __len__(self):
            return len(self.enqueued)

        def enqueue(self, fn, *args, **kwargs):
            self.enqueued.append((fn, args, kwargs))
            return kwargs.get("job_id")

    class _DummyWorker:
        def __init__(self, queues):
            self._queues = queues

        def queue_names(self):
            return self._queues

    # 1. Existing active RQ job -> returns deterministic job_id without re-enqueuing
    existing_active = _DummyJob("queued")
    monkeypatch.setattr(sq_mod, "build_redis_connection", lambda url: _DummyConn(True))
    monkeypatch.setattr(sq_mod, "Queue", _DummyQueue)
    monkeypatch.setattr(sq_mod.Job, "fetch", staticmethod(lambda rq_id, connection=None: existing_active))
    monkeypatch.setattr(
        sq_mod.Worker,
        "all",
        staticmethod(lambda connection=None: [_DummyWorker(["study"]), _DummyWorker(["other"])]),
    )

    from rq.job import validate_job_id

    q = sq_mod.RQStudyQueue("redis://redis:6379/0", job_timeout_seconds=480)
    rq_id_1 = q.enqueue_study_job("ws-1", "job-1")
    validate_job_id(rq_id_1)
    assert rq_id_1 == "study_ws-1_job-1"
    assert sum(len(inst.enqueued) for inst in _DummyQueue.instances) == 0

    h = q.health()
    assert h == {
        "mode": "rq_redis",
        "redis_ok": True,
        "worker_alive": True,
        "active_workers": 1,
        "queued_jobs": 0,
    }

    # 2. Stale failed RQ record while SQLite reclaimed PENDING -> deleted then freshly enqueued
    stale_failed = _DummyJob("failed")
    monkeypatch.setattr(sq_mod.Job, "fetch", staticmethod(lambda rq_id, connection=None: stale_failed))
    rq_id_2 = q.enqueue_study_job("ws-1", "job-2")
    validate_job_id(rq_id_2)
    assert rq_id_2 == "study_ws-1_job-2"
    assert stale_failed.deleted is True
    assert len(_DummyQueue.instances[-1].enqueued) == 1
    _fn, args, kwargs = _DummyQueue.instances[-1].enqueued[0]
    assert args == ("ws-1", "job-2")
    assert kwargs["job_id"] == "study_ws-1_job-2"
    assert kwargs["job_timeout"] == 480

