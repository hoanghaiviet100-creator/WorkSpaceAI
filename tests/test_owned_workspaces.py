from concurrent.futures import ThreadPoolExecutor
import hashlib
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.main import app
from backend.providers.embedding_provider import embedding_provider
from backend.repositories.account_repository import catalog


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "sqlite_db_path", str(tmp_path / "accounts.db"))
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")
    return TestClient(app)


def account(client, email):
    credentials = {"name": "Student", "email": email, "password": "my-test-passphrase"}
    created = client.post("/api/auth/register", json=credentials)
    assert created.status_code == 201, created.text
    return {"Authorization": "Bearer " + created.json()["token"]}


def workspace(client, auth):
    key = str(uuid4())
    result = client.post("/api/workspaces", headers=auth, json={"id": key, "name": "Notes"})
    assert result.status_code == 201, result.text
    return {**auth, "X-Workspace-ID": key}


def upload(client, headers, data, name="notes.txt"):
    result = client.post("/api/documents/upload", headers=headers, files={"file": (name, data)})
    assert result.status_code == 200, result.text
    return result.json()["document"]


def test_sessions_require_login_expire_and_revoke(client):
    headers = account(client, "owner@example.org")
    assert client.get("/api/documents", headers={"X-Workspace-ID": str(uuid4())}).status_code == 401
    assert client.get("/api/auth/me", headers=headers).json()["name"] == "Student"
    assert client.post("/api/runtime/provider", headers=headers, json={"provider": "ollama"}).status_code == 403
    assert client.post("/api/auth/login", json={"email": "owner@example.org", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/logout", headers=headers).is_success
    assert client.get("/api/workspaces", headers=headers).status_code == 401
    session = client.post("/api/auth/login", json={"email": "owner@example.org", "password": "my-test-passphrase"})
    assert session.is_success
    with catalog() as db:
        db.execute("UPDATE sessions SET expires=0")
    assert client.get("/api/workspaces", headers={"Authorization": "Bearer " + session.json()["token"]}).status_code == 401


def test_two_workspaces_isolate_uploads_chat_email_and_audit(client):
    a = workspace(client, account(client, "alice@example.org"))
    b = workspace(client, account(client, "bob@example.org"))
    wrong = {**b, "X-Workspace-ID": a["X-Workspace-ID"]}
    assert client.get("/api/documents", headers=wrong).status_code == 404
    assert client.get("/api/documents", headers=b).json() == []
    first = upload(client, a, b"Alice meets Monday.")
    other = upload(client, b, b"Bob meets Tuesday.")
    assert first["doc_id"] != other["doc_id"]
    doc_id = first["doc_id"]
    assert client.post("/api/documents/select", headers=b, json={"selected_doc_ids": [doc_id]}).status_code == 404
    assert client.get(f"/api/documents/{doc_id}/pages/1", headers=b).status_code == 404
    assert client.delete(f"/api/documents/{doc_id}", headers=b).status_code == 404
    assert client.post("/api/chat", headers=b, json={"query": "meeting?", "selected_doc_ids": [doc_id]}).status_code == 404
    # New client, same session and data on disk.
    fresh = TestClient(app)
    assert fresh.get(f"/api/documents/{doc_id}/pages/1", headers=a).json()["raw_text"] == "Alice meets Monday."
    draft = {"workspace_id": a["X-Workspace-ID"], "subject": "Report", "body": "Attached.",
             "recipients": "team@example.org", "attachments": [doc_id]}
    assert client.post("/api/email/draft", headers=b, json=draft).status_code == 400
    result = client.post("/api/email/draft", headers=a, json=draft)
    assert result.is_success, result.text
    url = "/api/email/" + result.json()["id"]
    assert client.post(url + "/approve", headers=b, json={"user_confirmed": True}).status_code == 404
    assert client.get(url + "/status", headers=b).status_code == 404
    approved = fresh.post(url + "/approve", headers=a, json={"user_confirmed": True}).json()
    assert approved["attachment_snapshot"][0]["file_hash"] == hashlib.sha256(b"Alice meets Monday.").hexdigest()
    assert fresh.post(url + "/send", headers=a, params={"reviewed_digest": approved["sha256_digest"]}).json()["status"] == "SENT"
    assert client.get("/api/email/audit-log", headers=b).json() == []
    assert len(client.get("/api/email/audit-log", headers=a).json()) == 1


def test_notebook_cas_and_atomic_uploads(client):
    headers = workspace(client, account(client, "writer@example.org"))
    note = client.get("/api/workspaces", headers=headers).json()[0]["note"]
    with ThreadPoolExecutor(2) as pool:
        writes = [pool.submit(client.put, "/api/workspace?revision=1", headers=headers, json={**note, "name": name})
                  for name in ("first edit", "second edit")]
        assert sorted(w.result().status_code for w in writes) == [200, 409]
        uploads = [pool.submit(upload, client, headers, data) for data in (b"version one", b"version two")]
        docs = [job.result() for job in uploads]
    assert {doc["version_id"] for doc in docs} == {"v1", "v2"}
    for doc in docs:
        page = client.get(f"/api/documents/{doc['doc_id']}/pages/1", headers=headers).json()
        assert page["doc_hash"] == doc["file_hash"]
    assert client.delete("/api/workspace?revision=1", headers=headers).status_code == 409
    assert client.delete("/api/workspace?revision=2", headers=headers).is_success
    assert client.get("/api/documents", headers=headers).status_code == 404


def test_upload_limits_rollback_and_csv_version(client):
    headers = workspace(client, account(client, "uploads@example.org"))
    too_large = client.post("/api/documents/upload", headers=headers,
                            files={"file": ("notes.txt", b"x" * (10 * 1024 * 1024 + 1))})
    assert too_large.status_code == 413
    stream = (b"x" * 1024 * 1024 for _ in range(12))
    oversized = client.post("/api/workspaces", headers={**headers, "Content-Type": "application/json"}, content=stream)
    assert oversized.status_code == 413
    assert client.get("/api/documents", headers=headers).json() == []
    csv = upload(client, headers, b"title,owner\n", "tasks.csv")
    assert csv["chunk_count"] == 0
    changed = upload(client, headers, b"title,owner\nReview,Alice\n", "tasks.csv")
    page = client.get(f"/api/documents/{changed['doc_id']}/pages/1", headers=headers).json()
    assert (page["doc_hash"], page["doc_version"]) == (changed["file_hash"], "v2")


def test_search_snapshot_reuses_embeddings_until_workspace_changes(client, monkeypatch):
    a = workspace(client, account(client, "first-search@example.org"))
    b = workspace(client, account(client, "second-search@example.org"))
    first = upload(client, a, b"The lab meets Monday.")
    second = upload(client, b, b"The lab meets Tuesday.")
    passage_batches = []
    encode = embedding_provider.embed_passages

    def record_passages(texts):
        passage_batches.append(texts)
        return encode(texts)

    monkeypatch.setattr(embedding_provider, "embed_passages", record_passages)

    def ask(headers, doc):
        response = client.post("/api/chat", headers=headers, json={
            "query": "When does the lab meet?", "selected_doc_ids": [doc["doc_id"]],
        })
        assert response.is_success, response.text

    ask(a, first)
    ask(a, first)
    ask(b, second)
    assert passage_batches == [["The lab meets Monday."], ["The lab meets Tuesday."]]
    assert client.delete(f"/api/documents/{first['doc_id']}", headers=a).is_success
    updated = upload(client, a, b"The lab meets Wednesday.")
    ask(a, updated)
    assert passage_batches[-1] == ["The lab meets Wednesday."]
