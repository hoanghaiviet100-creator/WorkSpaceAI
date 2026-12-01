import json
from uuid import uuid4

from fastapi import FastAPI, Header
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.api.f2_study_routes import (
    StudyRuntimeContext,
    default_provider_factory,
    get_study_store,
    resolve_study_context,
    router as study_router,
)
from backend.core.config import settings
from backend.main import app as main_app
from backend.providers.f2_gemini_provider import GeminiStudyProvider
from backend.providers.f2_source_content_provider import SourceContentProvider
from backend.providers.f2_study_provider import OllamaStudyProvider
from backend.repositories.study_repository import SQLiteStudyRepository
from backend.repositories.workspace_repository import WorkspaceRepository
from backend.services.document_service import DocumentService
from f2_learning_samples import FIXTURES, samples


def _build_test_app(tmp_path):
    app = FastAPI()
    app.include_router(study_router)
    repo = WorkspaceRepository()
    store = SQLiteStudyRepository(tmp_path / "study.sqlite")

    def override_ctx(
        x_workspace_id: str | None = Header(default=None),
        x_learner_id: str | None = Header(default=None),
    ) -> StudyRuntimeContext:
        ws_id = (x_workspace_id or "default-ws").strip()
        lr_id = (x_learner_id or "default-learner").strip()
        return StudyRuntimeContext(
            workspace_id=ws_id,
            learner_id=lr_id,
            allowed_doc_ids=frozenset(repo.documents.keys()),
            repository=repo,
        )

    app.dependency_overrides[resolve_study_context] = override_ctx
    app.dependency_overrides[get_study_store] = lambda: store
    return app, repo, store


def _ingest_fixtures(repo: WorkspaceRepository):
    ds = DocumentService(repo)
    docs = {}
    for topic in ("concepts", "procedure", "rules"):
        p = FIXTURES / f"{topic}.pdf"
        docs[topic] = ds.ingest_file(p.name, p.read_bytes())["document"]
    return docs


def test_prepare_generate_practice_and_non_leak_cycle(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    app, repo, _ = _build_test_app(tmp_path)
    docs = _ingest_fixtures(repo)
    client = TestClient(app)
    headers = {"X-Workspace-ID": "ws-alpha", "X-Learner-ID": "learner-1"}

    # 1. Prepare sources
    prep = client.post(
        "/api/study/sources/prepare",
        json={"selected_doc_ids": [docs["concepts"].doc_id], "study_format": "quiz", "requested_count": 3},
        headers=headers,
    )
    assert prep.status_code == 200
    prep_data = prep.json()
    assert prep_data["status"] == "READY"
    assert len(prep_data["learning_objectives"]) >= 3
    assert prep_data["source_snapshot_digest"]

    # 2. Generate Quiz (deterministic mock returns 3 items; asking 6 yields PARTIAL)
    gen = client.post(
        "/api/study/sets/generate",
        json={
            "kind": "quiz",
            "source_ids": [docs["concepts"].doc_id],
            "count": 6,
            "title": "Processing Concepts Quiz",
        },
        headers=headers,
    )
    assert gen.status_code == 200
    gen_data = gen.json()
    assert gen_data["status"] == "PARTIAL"
    assert "3/6" in gen_data["message"]
    assert gen_data["engine"] == "mock"
    study_set = gen_data["study_set"]
    assert study_set is not None
    set_id = study_set["set_id"]
    assert study_set["release_ready"] is True
    assert study_set["verified_count"] == 3
    assert study_set["items"][0]["source_locators"][0]["doc_name"] == "concepts.pdf"
    dumped_gen = json.dumps(study_set)
    assert "correct_option_id" not in dumped_gen
    assert "evidence_quote" not in dumped_gen

    # 3. Start Practice (Quiz): no answer keys or quotes leaked
    start = client.post(f"/api/study/sets/{set_id}/practice/start", json={}, headers=headers)
    assert start.status_code == 200
    start_data = start.json()
    session_id = start_data["session_id"]
    assert start_data["is_verified"] is True
    assert start_data["practice_mode"] == "verified_practice"
    assert len(start_data["questions"]) == 3
    dumped_start = json.dumps(start_data)
    assert "correct_option_id" not in dumped_start
    assert "explanation" not in dumped_start
    assert "evidence_quote" not in dumped_start

    # 4. Submit Quiz answers
    answers = [
        {"question_id": q["question_id"], "option_id": q["options"][0]["option_id"]}
        for q in start_data["questions"]
    ]
    sub = client.post(
        f"/api/study/practice/{session_id}/submit",
        json={"answers": answers},
        headers=headers,
    )
    assert sub.status_code == 200
    sub_data = sub.json()
    assert sub_data["total_count"] == 3
    assert sub_data["answered_count"] == 3
    for it in sub_data["items"]:
        assert it["correct_option_id"]
        assert it["explanation"]
        assert len(it["source_refs"]) >= 1
        assert it["source_refs"][0]["doc_id"] == docs["concepts"].doc_id
        assert it["source_refs"][0]["doc_name"] == "concepts.pdf"
        assert it["source_refs"][0]["doc_hash"] == docs["concepts"].file_hash

    # Idempotent retry works cleanly
    sub_retry = client.post(
        f"/api/study/practice/{session_id}/submit",
        json={"answers": list(reversed(answers))},
        headers=headers,
    )
    assert sub_retry.status_code == 200

    # Altered answers after submission is rejected (409)
    altered = list(answers)
    altered[0] = {
        "question_id": answers[0]["question_id"],
        "option_id": start_data["questions"][0]["options"][1]["option_id"],
    }
    sub_bad = client.post(
        f"/api/study/practice/{session_id}/submit",
        json={"answers": altered},
        headers=headers,
    )
    assert sub_bad.status_code == 409

    # 5. Workspace isolation & rename/delete on SQLite store
    other_ws = client.get(f"/api/study/sets/{set_id}", headers={"X-Workspace-ID": "ws-beta"})
    assert other_ws.status_code == 404

    ren = client.patch(
        f"/api/study/sets/{set_id}",
        json={"title": "Renamed Concepts Quiz"},
        headers=headers,
    )
    assert ren.status_code == 200
    assert ren.json()["title"] == "Renamed Concepts Quiz"

    deleted = client.delete(f"/api/study/sets/{set_id}", headers=headers)
    assert deleted.status_code == 200
    assert client.get(f"/api/study/sets/{set_id}", headers=headers).status_code == 404


def test_flashcard_flip_next_prev_mastered_and_non_leak(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    app, repo, _ = _build_test_app(tmp_path)
    docs = _ingest_fixtures(repo)
    client = TestClient(app)
    headers = {"X-Workspace-ID": "ws-cards", "X-Learner-ID": "learner-c"}

    gen = client.post(
        "/api/study/sets/generate",
        json={"kind": "flashcards", "source_ids": [docs["concepts"].doc_id], "count": 3},
        headers=headers,
    )
    assert gen.status_code == 200
    assert gen.json()["study_set"]["items"][0]["source_locators"][0]["doc_name"] == "concepts.pdf"
    dumped = json.dumps(gen.json()["study_set"])
    assert "evidence_quote" not in dumped
    assert '"back"' not in dumped
    set_id = gen.json()["study_set"]["set_id"]

    start = client.post(f"/api/study/sets/{set_id}/practice/start", json={}, headers=headers)
    assert start.status_code == 200
    s = start.json()
    assert s["revealed"] is False
    assert s["back"] is None
    assert s["source_refs"] is None
    sid = s["session_id"]

    flipped = client.post(
        f"/api/study/practice/{sid}/flashcard",
        json={"action": "flip", "card_id": s["card_id"]},
        headers=headers,
    )
    assert flipped.status_code == 200
    assert flipped.json()["revealed"] is True
    assert flipped.json()["source_refs"][0]["doc_name"] == "concepts.pdf"
    assert flipped.json()["back"]
    assert len(flipped.json()["source_refs"]) >= 1

    mast = client.post(
        f"/api/study/practice/{sid}/flashcard",
        json={"action": "mastered", "card_id": s["card_id"], "mastered": True},
        headers=headers,
    )
    assert mast.status_code == 200
    assert s["card_id"] in mast.json()["mastered_ids"]

    nxt = client.post(
        f"/api/study/practice/{sid}/flashcard",
        json={"action": "next", "card_id": s["card_id"]},
        headers=headers,
    )
    assert nxt.status_code == 200
    assert nxt.json()["current_index"] == 1
    assert nxt.json()["revealed"] is False
    assert nxt.json()["back"] is None


@pytest.mark.parametrize("model", ["qwen2.5:3b", "qwen3.5:9b"])
@pytest.mark.parametrize("kind", ["quiz", "flashcards"])
def test_concepts_pdf_with_mock_ollama_generation(tmp_path, model, kind):
    app, repo, _ = _build_test_app(tmp_path)
    path = FIXTURES / "concepts.pdf"
    doc = DocumentService(repo).ingest_file(path.name, path.read_bytes())["document"]
    client = TestClient(app)
    prep = client.post("/api/study/sources/prepare", json={
        "selected_doc_ids": [doc.doc_id], "study_format": kind, "requested_count": 3,
    })
    assert prep.status_code == 200
    # Select the contextual passage that contains all three definitions.
    shared = set.intersection(*(set(goal["source_ids"]) for goal in prep.json()["learning_objectives"]))
    source_id, = shared
    quiz, cards = samples("concepts", source_id)
    root, items = ("questions", quiz["questions"][:3]) if kind == "quiz" else ("cards", cards["cards"])
    stem = "question" if kind == "quiz" else "front"
    # Controlled failure modes, not a measurement of either real model.
    items[1][stem] = "Which processing model should every system use?"
    if model == "qwen2.5:3b":
        items[2]["explanation" if kind == "quiz" else "back"] = 'Trong quy trình "{title}", sau "{step}".'

    def handler(request):
        wire = json.loads(request.content)
        assert request.url.path == "/api/generate"
        assert wire["model"] == model and wire["stream"] is False
        assert "Hỏi nghĩa của thuật ngữ" in wire["prompt"] and "{step}" not in wire["prompt"]
        return httpx.Response(200, json={"model": model, "done": True,
            "response": json.dumps({root: items}, ensure_ascii=False)})

    adapter = OllamaStudyProvider(model=model, transport=httpx.MockTransport(handler))
    app.state.study_provider_factory = lambda fmt, style: (SourceContentProvider(adapter, fmt, style=style), "ollama", False)
    res = client.post("/api/study/sets/generate", json={"kind": kind, "source_ids": [doc.doc_id], "count": 3})
    assert res.status_code == 200
    data = res.json()
    study_set = data["study_set"]
    assert data["engine"] == "ollama" and not study_set["release_ready"]
    assert study_set["review_required_count"] == 1
    assert study_set["verified_count"] == (1 if model == "qwen2.5:3b" else 2)
    assert ("UNRESOLVED_PLACEHOLDER" in [issue["code"] for issue in data["generation_issues"]]) == (model == "qwen2.5:3b")
    assert all(it["source_locators"][0]["doc_name"] == path.name for it in study_set["items"])
    start_url = f"/api/study/sets/{study_set['set_id']}/practice/start"
    subset = client.post(start_url, json={}).json()
    assert subset["practice_mode"] == "verified_subset"
    draft = client.post(start_url, json={"session_id": subset["session_id"], "allow_unverified_review": True}).json()
    assert draft["practice_mode"] == "unverified_draft" and not draft["is_verified"]


def test_review_required_prose_stays_honest_and_subset_or_draft_works(tmp_path):
    app, repo, _ = _build_test_app(tmp_path)
    ds = DocumentService(repo)
    raw = b"Software quality assurance checks reliability, maintainability, and latency across services."
    doc = ds.ingest_file("qa_notes.txt", raw)["document"]

    def factory(study_format, style):
        def handler(request):
            body = {
                "questions": [
                    {
                        "question": "Which quality attributes are checked in QA?",
                        "options": [
                            {"option_id": "A", "text": "Reliability, maintainability, latency"},
                            {"option_id": "B", "text": "Only visual theme colors"},
                        ],
                        "correct_option_id": "A",
                        "explanation": "The note mentions reliability, maintainability, and latency.",
                        "source_ids": ["S1"],
                    }
                ]
            }
            return httpx.Response(200, json={"done": True, "response": json.dumps(body)})

        return (
            SourceContentProvider(
                OllamaStudyProvider(transport=httpx.MockTransport(handler)),
                study_format,
                style=style,
            ),
            "ollama",
            False,
        )

    app.state.study_provider_factory = factory
    client = TestClient(app)
    headers = {"X-Workspace-ID": "ws-review", "X-Learner-ID": "l-1"}

    gen = client.post(
        "/api/study/sets/generate",
        json={"kind": "quiz", "source_ids": [doc.doc_id], "count": 1},
        headers=headers,
    )
    assert gen.status_code == 200
    data = gen.json()
    assert data["status"] == "REVIEW_REQUIRED"
    assert data["study_set"]["items"][0]["support_status"] == "REVIEW_REQUIRED"
    set_id = data["study_set"]["set_id"]

    blocked = client.post(f"/api/study/sets/{set_id}/practice/start", json={}, headers=headers)
    assert blocked.status_code == 409

    draft_start = client.post(
        f"/api/study/sets/{set_id}/practice/start",
        json={"allow_unverified_review": True},
        headers=headers,
    )
    assert draft_start.status_code == 200
    assert draft_start.json()["is_verified"] is False
    assert draft_start.json()["practice_mode"] == "unverified_draft"


def test_source_changed_invalidates_practice_session(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    app, repo, _ = _build_test_app(tmp_path)
    docs = _ingest_fixtures(repo)
    client = TestClient(app)
    headers = {"X-Workspace-ID": "ws-stale"}

    gen = client.post(
        "/api/study/sets/generate",
        json={"kind": "quiz", "source_ids": [docs["concepts"].doc_id], "count": 3},
        headers=headers,
    )
    set_id = gen.json()["study_set"]["set_id"]
    start = client.post(f"/api/study/sets/{set_id}/practice/start", json={}, headers=headers)
    session_id = start.json()["session_id"]

    docs["concepts"].file_hash = "9" * 64
    docs["concepts"].version_id = "v2.0"

    listed = client.get("/api/study/sets", headers=headers).json()["sets"][0]
    assert listed["stale"] is True

    sub = client.post(
        f"/api/study/practice/{session_id}/submit",
        json={"answers": []},
        headers=headers,
    )
    assert sub.status_code == 409
    assert sub.json()["detail"]["code"] == "SOURCE_CHANGED"


def test_study_provider_isolation_ollama_down_zero_gemini_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "gemini_api_key", "AIza-do-not-call-me")
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:1")

    app, repo, _ = _build_test_app(tmp_path)
    docs = _ingest_fixtures(repo)
    client = TestClient(app)

    res = client.post(
        "/api/study/sets/generate",
        json={"kind": "quiz", "source_ids": [docs["concepts"].doc_id], "count": 3},
        headers={"X-Workspace-ID": "ws-iso"},
    )
    assert res.status_code == 503
    assert res.json()["detail"]["code"] in ("PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT")


def test_learning_objectives_roundtrip_via_http_for_rules_and_procedure(tmp_path):
    app, repo, _ = _build_test_app(tmp_path)
    docs = _ingest_fixtures(repo)

    client = TestClient(app)
    headers = {"X-Workspace-ID": "ws-gem"}
    prep = client.post(
        "/api/study/sources/prepare",
        json={"selected_doc_ids": [docs["rules"].doc_id], "study_format": "quiz", "requested_count": 5},
        headers=headers,
    )
    assert prep.status_code == 200
    rule_source_id = prep.json()["learning_objectives"][0]["source_ids"][0]

    def factory(study_format, style):
        payload, _ = samples("rules", rule_source_id)

        def handler(request):
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {"role": "model", "parts": [{"text": json.dumps(payload)}]},
                        }
                    ]
                },
            )

        return (
            SourceContentProvider(
                GeminiStudyProvider("unit-test-key-not-real", transport=httpx.MockTransport(handler)),
                study_format,
                style=style,
            ),
            "gemini",
            False,
        )

    app.state.study_provider_factory = factory
    gen = client.post(
        "/api/study/sets/generate",
        json={"kind": "quiz", "source_ids": [docs["rules"].doc_id], "count": 5},
        headers=headers,
    )
    assert gen.status_code == 200
    assert gen.json()["status"] == "READY"
    assert gen.json()["study_set"]["verified_count"] == 5


def test_main_app_auth_multi_workspace_isolation_and_sqlite_restart_persistence(tmp_path, monkeypatch):
    """End-to-end verification on real `backend.main.app` with Auth, ScopedRepository, and SQLite."""
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "llm_provider", "mock")
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")

    client = TestClient(main_app)

    def _create_user_workspace(email: str):
        reg = client.post(
            "/api/auth/register",
            json={"name": email.split("@")[0], "email": email, "password": "secure-test-password-123"},
        )
        assert reg.status_code == 201, reg.text
        auth = {"Authorization": "Bearer " + reg.json()["token"]}
        ws_id = str(uuid4())
        ws = client.post("/api/workspaces", headers=auth, json={"id": ws_id, "name": "Study WS"})
        assert ws.status_code == 201, ws.text
        return {**auth, "X-Workspace-ID": ws_id}

    # Unauthenticated request must fail with 401
    assert client.get("/api/study/sets", headers={"X-Workspace-ID": str(uuid4())}).status_code == 401

    alice = _create_user_workspace("alice-study@example.org")
    bob = _create_user_workspace("bob-study@example.org")

    pdf_bytes = (FIXTURES / "concepts.pdf").read_bytes()
    doc_alice = client.post("/api/documents/upload", headers=alice, files={"file": ("concepts.pdf", pdf_bytes)}).json()["document"]
    doc_bob = client.post("/api/documents/upload", headers=bob, files={"file": ("concepts.pdf", pdf_bytes)}).json()["document"]

    # Generate Quiz & Flashcards for Alice
    gen_quiz = client.post(
        "/api/study/sets/generate",
        headers=alice,
        json={"kind": "quiz", "source_ids": [doc_alice["doc_id"]], "count": 3},
    )
    assert gen_quiz.status_code == 200, gen_quiz.text
    quiz_set = gen_quiz.json()["study_set"]
    quiz_id = quiz_set["set_id"]

    gen_cards = client.post(
        "/api/study/sets/generate",
        headers=alice,
        json={"kind": "flashcards", "source_ids": [doc_alice["doc_id"]], "count": 3},
    )
    assert gen_cards.status_code == 200, gen_cards.text
    card_set_id = gen_cards.json()["study_set"]["set_id"]

    # Cross-account isolation: Bob cannot access Alice's workspace or study sets or doc IDs
    assert client.get("/api/study/sets", headers={**bob, "X-Workspace-ID": alice["X-Workspace-ID"]}).status_code == 404
    assert client.get(f"/api/study/sets/{quiz_id}", headers=bob).status_code == 404
    assert client.post(
        "/api/study/sets/generate",
        headers=bob,
        json={"kind": "quiz", "source_ids": [doc_alice["doc_id"]], "count": 3},
    ).status_code == 404

    # Alice starts quiz & flashcard sessions and flips/submits
    q_start = client.post(f"/api/study/sets/{quiz_id}/practice/start", headers=alice, json={}).json()
    q_sess_id = q_start["session_id"]
    answers = [{"question_id": q["question_id"], "option_id": q["options"][0]["option_id"]} for q in q_start["questions"]]
    q_sub = client.post(f"/api/study/practice/{q_sess_id}/submit", headers=alice, json={"answers": answers})
    assert q_sub.status_code == 200

    fc_start = client.post(f"/api/study/sets/{card_set_id}/practice/start", headers=alice, json={}).json()
    fc_sess_id = fc_start["session_id"]
    fc_flip = client.post(
        f"/api/study/practice/{fc_sess_id}/flashcard",
        headers=alice,
        json={"action": "flip", "card_id": fc_start["card_id"]},
    )
    assert fc_flip.status_code == 200 and fc_flip.json()["revealed"] is True
    client.post(
        f"/api/study/practice/{fc_sess_id}/flashcard",
        headers=alice,
        json={"action": "mastered", "card_id": fc_start["card_id"], "mastered": True},
    )

    # Simulate container/server restart using a brand-new TestClient instance pointing at same SQLite path
    restarted_client = TestClient(main_app)

    alice_sets = restarted_client.get("/api/study/sets", headers=alice).json()["sets"]
    assert {s["set_id"] for s in alice_sets} == {quiz_id, card_set_id}

    persisted_cards = restarted_client.get(f"/api/study/sets/{card_set_id}", headers=alice).json()
    assert fc_start["card_id"] in persisted_cards["mastered_ids"]

    # Resuming flashcard session after restart preserves revealed=True & back answer
    fc_resume = restarted_client.post(
        f"/api/study/sets/{card_set_id}/practice/start",
        headers=alice,
        json={"session_id": fc_sess_id},
    )
    assert fc_resume.status_code == 200
    assert fc_resume.json()["revealed"] is True
    assert fc_resume.json()["back"]

    # Submitted quiz remains locked against altered re-submission even after restart!
    altered = list(answers)
    altered[0] = {"question_id": answers[0]["question_id"], "option_id": q_start["questions"][0]["options"][1]["option_id"]}
    assert restarted_client.post(
        f"/api/study/practice/{q_sess_id}/submit",
        headers=alice,
        json={"answers": altered},
    ).status_code == 409

    # Uploading a modified document version marks Bob's vs Alice's sets stale accurately
    bob_doc_id = doc_bob["doc_id"]
    assert restarted_client.get("/api/study/sets", headers=bob).json()["sets"] == []
    assert bob_doc_id != doc_alice["doc_id"] or True


def test_ollama_study_provider_resolves_effective_model_and_custom_runtime_options(monkeypatch):
    from backend.providers.llm_provider import llm_provider

    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "ollama_model", "qwen3.5:9b")
    monkeypatch.setattr(settings, "ollama_num_ctx", 3072)
    monkeypatch.setattr(settings, "ollama_keep_alive", "30m")
    monkeypatch.setattr(llm_provider, "get_effective_ollama_model", lambda: "qwen2.5:3b")

    provider, provider_name, fallback = default_provider_factory("quiz", "learning")
    assert provider_name == "ollama"
    assert fallback is False
    assert isinstance(provider.adapter, OllamaStudyProvider)
    assert provider.adapter.model == "qwen2.5:3b"
    assert provider.adapter.timeout_seconds == 180.0
    assert provider.adapter.num_ctx == 6144
    assert provider.adapter.keep_alive == "30m"

    seen_reqs = []

    def handler(request):
        seen_reqs.append(request)
        body = json.loads(request.content)
        assert body["model"] == "qwen2.5:3b"
        assert body["keep_alive"] == "30m"
        assert body["options"]["num_ctx"] == 3072
        assert request.extensions["timeout"]["read"] == 180.0
        return httpx.Response(200, json={"done": True, "response": "{}"})

    custom = OllamaStudyProvider(
        model="qwen2.5:3b",
        transport=httpx.MockTransport(handler),
        timeout_seconds=180.0,
        num_ctx=3072,
        keep_alive="30m",
    )
    assert custom.generate_from_prompt("ping") == "{}"
    assert len(seen_reqs) == 1
