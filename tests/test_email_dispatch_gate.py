from concurrent.futures import ThreadPoolExecutor
from email import message_from_string, policy
import hashlib
from importlib import import_module
from threading import Barrier
from unittest.mock import MagicMock, Mock

from tests.fixture_app import feature_client
import pytest

from backend.algorithms.email_state_machine import verify_and_lock_for_send
from backend.core.config import settings
from backend.core.schemas import DocumentMetadata
from backend.repositories.draft_repository import DraftRepository
email_module = import_module("backend.services.email_service")
email_service = email_module.email_service


@pytest.fixture
def mailbox(tmp_path, monkeypatch):
    monkeypatch.setattr(email_service, "draft_repo", DraftRepository(tmp_path / "email.db"))
    monkeypatch.setattr(email_module, "UPLOAD_CACHE_DIR", tmp_path)
    content = b"Reviewed bytes\n"
    meta = DocumentMetadata(doc_id="notes", doc_name="notes.txt", version_id="v1",
                            file_hash=hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(email_service.workspace_repo, "documents", {"notes": meta})
    (tmp_path / "notes").write_bytes(content)
    monkeypatch.setattr(settings, "email_dispatch_mode", "gmail_real")
    monkeypatch.setattr(settings, "gmail_sender_email", "sender@example.org")
    monkeypatch.setattr(settings, "gmail_app_password", "mock-password")
    monkeypatch.setattr(settings, "smtp_port", 587)
    smtp = MagicMock()
    monkeypatch.setattr("smtplib.SMTP", smtp)
    relay = smtp.return_value.__enter__.return_value
    relay.sendmail.return_value = {}
    return feature_client(), relay


def draft_url(client):
    response = client.post("/api/email/draft", json={
        "workspace_id": "11111111-1111-1111-1111-111111111111", "recipients": "reader@example.org",
        "subject": "Review | notes", "body": " Exact body\n", "attachments": ["notes"],
    })
    assert response.status_code == 200, response.text
    return "/api/email/" + response.json()["id"]


def approve(client, url, **edits):
    response = client.post(url + "/approve", json={"user_confirmed": True, **edits})
    assert response.status_code == 200, response.text
    return response.json()


def test_racing_http_requests_submit_one_reviewed_mime_message(mailbox, tmp_path, monkeypatch):
    client, relay = mailbox
    url = draft_url(client)
    version = approve(client, url)
    doc = version["attachment_snapshot"][0]
    original = (tmp_path / "notes").read_bytes()
    assert doc == {"doc_id": "notes", "doc_name": "notes.txt", "version_id": "v1",
                   "file_hash": hashlib.sha256(original).hexdigest()}
    # Both workers have independently read APPROVED before either acquires the SQLite claim.
    both_ready = Barrier(2)
    def verify_together(*args):
        both_ready.wait(timeout=5)
        return verify_and_lock_for_send(*args)
    monkeypatch.setattr(email_module, "verify_and_lock_for_send", verify_together)
    params = {"reviewed_digest": version["sha256_digest"]}
    with ThreadPoolExecutor(2) as pool:
        attempts = [pool.submit(client.post, url + "/send", params=params) for _ in range(2)]
        assert sorted(f.result().status_code for f in attempts) == [200, 409]
    relay.sendmail.assert_called_once()
    _, recipients, raw = relay.sendmail.call_args.args
    msg = message_from_string(raw, policy=policy.default)
    assert recipients == [str(msg["To"])] == ["reader@example.org"]
    assert msg["Subject"] == version["subject"]
    assert msg.get_body().get_content() == version["body"]
    attachment, = msg.iter_attachments()
    assert attachment.get_filename() == doc["doc_name"]
    assert attachment.get_payload(decode=True) == original == (tmp_path / "notes").read_bytes()
    # Reopen the file with an independent repository, as a restarted worker would.
    persisted = DraftRepository(tmp_path / "email.db").get(version["id"])
    assert (persisted.fsm_state, persisted.dispatch_mode) == ("SENT", "gmail_real")
    assert client.post(url + "/approve", json={"user_confirmed": True}).status_code == 409


@pytest.mark.parametrize("change", ["doc_name", "version_id", "replace_file", "remove_id", "body"])
def test_changed_snapshot_revoked_before_smtp(mailbox, tmp_path, change):
    client, relay = mailbox
    url = draft_url(client)
    version = approve(client, url)
    meta = email_service.workspace_repo.documents["notes"]
    if change == "replace_file":
        (tmp_path / "notes").write_bytes(b"Same filename, new content")
        meta.file_hash = hashlib.sha256((tmp_path / "notes").read_bytes()).hexdigest()
    elif change in ("remove_id", "body"):
        stored = email_service.draft_repo.get(version["id"])
        if change == "remove_id":
            stored.attachments = []
        else:
            stored.body += " "
        email_service.draft_repo.save(stored)
    else:
        setattr(meta, change, "changed")
    response = client.post(url + "/send", params={"reviewed_digest": version["sha256_digest"]})
    assert response.status_code == 409
    assert email_service.draft_repo.get(version["id"]).fsm_state == "DRAFT"
    relay.sendmail.assert_not_called()


def test_studio_and_stale_tabs_require_current_approval(mailbox):
    client, relay = mailbox
    url = draft_url(client)
    studio = url.replace("/email/", "/email/studio/") + "/send"
    assert client.post(studio, params={"reviewed_digest": "unapproved"}).status_code == 409
    assert client.post(url + "/approve", json={}).status_code == 403
    first = approve(client, url)
    second = approve(client, url, revision=first["revision"], subject="Edited in another tab")
    assert client.post(url + "/approve", json={
        "revision": first["revision"], "user_confirmed": True, "body": "Stale edit",
    }).status_code == 409
    assert client.post(url + "/send", params={"reviewed_digest": first["sha256_digest"]}).status_code == 409
    relay.sendmail.assert_not_called()
    assert client.post(studio, params={"reviewed_digest": second["sha256_digest"]}).json()["status"] == "SENT"
    relay.sendmail.assert_called_once()


def test_ambiguous_handoff_blocks_legacy_and_modern_retries(mailbox):
    client, relay = mailbox
    url = draft_url(client)
    version = approve(client, url)
    relay.sendmail.side_effect = TimeoutError()
    params = {"reviewed_digest": version["sha256_digest"]}
    assert client.post(url + "/send", params=params).json()["status"] == "DELIVERY_UNKNOWN"
    assert client.post(url + "/send", params=params).status_code == 409
    assert client.post(url.replace("/email/", "/email/approve/"), params={
        "subject": "Retry", "body": "Body", "recipient_email": "reader@example.org",
        "user_confirmed": True,
    }).status_code >= 400
    relay.sendmail.assert_called_once()


def test_generated_drafts_without_recipient_are_editable(mailbox, monkeypatch):
    client, relay = mailbox
    monkeypatch.setattr(email_service.provider, "generate_email_draft", Mock(return_value=("Meeting", "Hello")))
    ids = [client.post("/api/email/generate", json={"prompt": "Meeting"}).json()["draft_id"] for _ in range(2)]
    assert ids[0] != ids[1]
    url = "/api/email/" + ids[0]
    assert client.post(url + "/approve", json={"user_confirmed": True}).status_code == 400
    assert approve(client, url, recipients="reader@example.org")["fsm_state"] == "APPROVED"
    relay.sendmail.assert_not_called()


def test_email_drafting_uses_selected_ollama_even_when_gemini_is_configured(mailbox, monkeypatch):
    client, relay = mailbox
    provider = email_service.provider
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "gemini_api_key", "test-key-present")
    local = Mock(return_value='{"subject":"Deadline","body":"Please confirm the deadline."}')
    cloud = Mock()
    monkeypatch.setattr(provider, "call_ollama", local)
    monkeypatch.setattr(provider, "call_gemini", cloud)
    request = {"prompt": "Draft an email asking for the deadline."}
    draft = client.post("/api/email/generate", json=request)
    assert draft.status_code == 200
    assert draft.json()["subject"] == "Deadline"
    assert local.call_args.kwargs == {"enforce_json": True}
    local.return_value = None
    assert client.post("/api/email/generate", json=request).status_code == 503
    assert client.post("/api/chat", json={"query": "Draft an email to reader@example.org."}).status_code == 503
    cloud.assert_not_called()
    relay.sendmail.assert_not_called()


def test_mock_approval_cannot_be_used_for_real_dispatch(mailbox, monkeypatch):
    client, relay = mailbox
    url = draft_url(client)
    monkeypatch.setattr(settings, "email_dispatch_mode", "local_mock")
    first = approve(client, url)
    monkeypatch.setattr(settings, "email_dispatch_mode", "gmail_real")
    params = {"reviewed_digest": first["sha256_digest"]}
    assert client.post(url + "/send", params=params).status_code == 412
    second = approve(client, url, revision=first["revision"], expected_mode="gmail_real")
    assert first["sha256_digest"] != second["sha256_digest"]
    assert client.post(url + "/send", params=params).status_code == 409
    relay.sendmail.assert_not_called()
