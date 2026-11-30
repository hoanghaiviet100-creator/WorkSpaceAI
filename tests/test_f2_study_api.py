import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

from backend.api.f2_study_routes import (
    InMemoryStudyStore,
    router as study_router,
)
from backend.core.config import settings
from backend.providers.f2_gemini_provider import GeminiStudyProvider
from backend.providers.f2_source_content_provider import SourceContentProvider
from backend.providers.f2_study_provider import OllamaStudyProvider
from backend.repositories.workspace_repository import WorkspaceRepository
from backend.services.document_service import DocumentService
from f2_learning_samples import FIXTURES, samples


def _build_test_app():
    app = FastAPI()
    app.include_router(study_router)
    repo = WorkspaceRepository()
    store = InMemoryStudyStore()
    persistence_events = []

    class FakePersistence:
        def save_study_set(self, record):
            persistence_events.append(("save_set", record["set_id"], record["status"]))

        def delete_study_set(self, workspace_id, set_id):
            persistence_events.append(("delete_set", set_id))

        def save_practice_session(self, session_record):
            persistence_events.append(("save_session", session_record["session_id"]))

    app.state.workspace_repository = repo
    app.state.study_store = store
    app.state.study_persistence = FakePersistence()
    return app, repo, store, persistence_events


def _ingest_fixtures(repo: WorkspaceRepository):
    ds = DocumentService(repo)
    docs = {}
    for topic in ("concepts", "procedure", "rules"):
        p = FIXTURES / f"{topic}.pdf"
        docs[topic] = ds.ingest_file(p.name, p.read_bytes())["document"]
    return docs


def test_prepare_generate_practice_and_non_leak_cycle(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    app, repo, _, persistence_events = _build_test_app()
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

    # 2. Generate Quiz (deterministic mock returns 3 items for 3 concepts; asking for 6 yields PARTIAL!)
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
    # Non-leakage check on generate response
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
        assert it["source_refs"][0]["doc_hash"] == docs["concepts"].file_hash

    # Idempotent retry with same answers works cleanly
    sub_retry = client.post(
        f"/api/study/practice/{session_id}/submit",
        json={"answers": list(reversed(answers))},
        headers=headers,
    )
    assert sub_retry.status_code == 200

    # Changing answers after submission is rejected (409)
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

    # 5. Workspace / Learner isolation & rename/delete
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
    assert ("save_set", set_id, "PARTIAL") in persistence_events
    assert ("delete_set", set_id) in persistence_events


def test_flashcard_flip_next_prev_mastered_and_non_leak(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    app, repo, _, _ = _build_test_app()
    docs = _ingest_fixtures(repo)
    client = TestClient(app)
    headers = {"X-Workspace-ID": "ws-cards", "X-Learner-ID": "learner-c"}

    gen = client.post(
        "/api/study/sets/generate",
        json={"kind": "flashcards", "source_ids": [docs["concepts"].doc_id], "count": 3},
        headers=headers,
    )
    assert gen.status_code == 200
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

    # Flip reveals back + source_refs
    flipped = client.post(
        f"/api/study/practice/{sid}/flashcard",
        json={"action": "flip", "card_id": s["card_id"]},
        headers=headers,
    )
    assert flipped.status_code == 200
    assert flipped.json()["revealed"] is True
    assert flipped.json()["back"]
    assert len(flipped.json()["source_refs"]) >= 1

    # Mastered toggles
    mast = client.post(
        f"/api/study/practice/{sid}/flashcard",
        json={"action": "mastered", "card_id": s["card_id"], "mastered": True},
        headers=headers,
    )
    assert mast.status_code == 200
    assert s["card_id"] in mast.json()["mastered_ids"]

    # Next card hides back again
    nxt = client.post(
        f"/api/study/practice/{sid}/flashcard",
        json={"action": "next", "card_id": s["card_id"]},
        headers=headers,
    )
    assert nxt.status_code == 200
    assert nxt.json()["current_index"] == 1
    assert nxt.json()["revealed"] is False
    assert nxt.json()["back"] is None


def test_review_required_prose_stays_honest_and_subset_or_draft_works():
    app, repo, _, _ = _build_test_app()
    ds = DocumentService(repo)
    raw = b"Software quality assurance checks reliability, maintainability, and latency across services."
    doc = ds.ingest_file("qa_notes.txt", raw)["document"]

    # Mock LLM output: 1 natural prose question (REVIEW_REQUIRED)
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

    # Strict start without confirmation blocks with 409
    blocked = client.post(f"/api/study/sets/{set_id}/practice/start", json={}, headers=headers)
    assert blocked.status_code == 409

    # Explicit draft acknowledgement starts UNVERIFIED_DRAFT preview session
    draft_start = client.post(
        f"/api/study/sets/{set_id}/practice/start",
        json={"allow_unverified_review": True},
        headers=headers,
    )
    assert draft_start.status_code == 200
    assert draft_start.json()["is_verified"] is False
    assert draft_start.json()["practice_mode"] == "unverified_draft"


def test_source_changed_invalidates_practice_session(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "mock")
    app, repo, _, _ = _build_test_app()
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

    # Simulate document edit / re-upload hash change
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


def test_study_provider_isolation_ollama_down_zero_gemini_calls(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "gemini_api_key", "AIza-do-not-call-me")
    monkeypatch.setattr(settings, "ollama_base_url", "http://127.0.0.1:1")

    app, repo, _, _ = _build_test_app()
    docs = _ingest_fixtures(repo)
    client = TestClient(app)

    res = client.post(
        "/api/study/sets/generate",
        json={"kind": "quiz", "source_ids": [docs["concepts"].doc_id], "count": 3},
        headers={"X-Workspace-ID": "ws-iso"},
    )
    assert res.status_code == 503
    assert res.json()["detail"]["code"] in ("PROVIDER_UNAVAILABLE", "PROVIDER_TIMEOUT")


def test_learning_objectives_roundtrip_via_http_for_rules_and_procedure():
    app, repo, _, _ = _build_test_app()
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
