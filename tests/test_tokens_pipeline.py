from datetime import timedelta
from urllib.parse import urlparse

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.documents.models import Document, DocumentStatus, ProcessingJob
from apps.documents.services import InvalidTransition, transition
from apps.documents.tasks import (
    dispatch_pending_jobs,
    expire_stale_pending_uploads,
    process_document,
    purge_expired_tokens,
)
from apps.documents.tokens import issue_token
from tests.conftest import complete, create_intent, make_ready, pdf_bytes, png_bytes, upload_bytes

pytestmark = pytest.mark.django_db


def test_upload_token_single_use(client):
    data = b"single use token"
    intent = create_intent(client, data=data)
    assert upload_bytes(client, intent, data).status_code == 200
    assert upload_bytes(client, intent, data).status_code == 403


def test_upload_token_tampered_and_garbage(client):
    intent = create_intent(client, data=b"tamper target")
    path = urlparse(intent.data["upload"]["url"]).path
    tampered = path[:-3] + "abc/"
    anon = APIClient()
    assert anon.put(tampered, data=b"tamper target",
                    content_type="application/octet-stream").status_code == 403
    assert anon.put("/api/v1/documents/upload/garbage/", data=b"x",
                    content_type="application/octet-stream").status_code == 403


def test_upload_token_expired(client):
    intent = create_intent(client, data=b"expired token")
    doc = Document.objects.get(id=intent.data["document"]["id"])
    token = issue_token(doc, "upload", ttl_seconds=-10)
    r = APIClient().put(f"/api/v1/documents/upload/{token}/", data=b"expired token",
                        content_type="application/octet-stream")
    assert r.status_code == 403
    assert r.data["error"]["code"] == "token_expired"


def test_wrong_purpose_token_rejected(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    doc = Document.objects.get(id=doc_id)
    upload_token = issue_token(doc, "upload", 300)
    r = APIClient().get(f"/api/v1/documents/download/{upload_token}/")
    assert r.status_code == 403


def test_state_machine_rejects_illegal_transitions(client):
    intent = create_intent(client)
    doc = Document.objects.get(id=intent.data["document"]["id"])
    with pytest.raises(InvalidTransition):
        transition(doc, DocumentStatus.PROCESSING)
    with pytest.raises(InvalidTransition):
        transition(doc, DocumentStatus.PENDING_UPLOAD)


def test_png_metadata_extracted(client, django_capture_on_commit_callbacks):
    data = png_bytes(7, 5)
    doc_id = make_ready(client, django_capture_on_commit_callbacks, data=data,
                        filename="pic.png", content_type="image/png")
    detail = client.get(f"/api/v1/documents/{doc_id}/").data
    assert detail["status"] == "READY"
    assert detail["metadata"]["width"] == 7 and detail["metadata"]["height"] == 5
    assert detail["metadata"]["format"] == "PNG"


def test_pdf_page_count_extracted(client, django_capture_on_commit_callbacks):
    data = pdf_bytes()
    doc_id = make_ready(client, django_capture_on_commit_callbacks, data=data,
                        filename="doc.pdf", content_type="application/pdf")
    detail = client.get(f"/api/v1/documents/{doc_id}/").data
    assert detail["status"] == "READY"
    assert detail["metadata"]["page_count"] == 2


def test_markdown_extracted(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks,
                        data=b"# Title\n\nSome **markdown** body text.\n",
                        filename="readme.md", content_type="text/markdown")
    detail = client.get(f"/api/v1/documents/{doc_id}/").data
    assert detail["status"] == "READY" and detail["word_count"] >= 5


def test_pipeline_failure_retries_then_dead_letters(
        client, django_capture_on_commit_callbacks, monkeypatch):
    import apps.documents.tasks as tasks

    def boom(content_type, data):
        raise RuntimeError("extractor exploded")

    monkeypatch.setattr(tasks, "extract", boom)
    data = b"will fail extraction"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "FAILED"
    assert "extractor exploded" not in doc.failure_reason  # no internal leak
    assert "RuntimeError" in doc.failure_reason
    assert doc.retry_count == 3
    job = doc.jobs.get()
    assert job.status == "DEAD" and job.attempts == 3
    assert "extractor exploded" not in job.last_error


def test_manual_retry_after_failure(client, django_capture_on_commit_callbacks, monkeypatch):
    import apps.documents.tasks as tasks

    real_extract = tasks.extract
    monkeypatch.setattr(tasks, "extract",
                        lambda ct, data: (_ for _ in ()).throw(RuntimeError("down")))
    data = b"retry me please"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    assert Document.objects.get(id=doc_id).status == "FAILED"
    monkeypatch.setattr(tasks, "extract", real_extract)
    with django_capture_on_commit_callbacks(execute=True):
        r = client.post(f"/api/v1/documents/{doc_id}/retry/")
    assert r.status_code == 202
    assert Document.objects.get(id=doc_id).status == "READY"


def test_retry_non_failed_is_409(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    assert client.post(f"/api/v1/documents/{doc_id}/retry/").status_code == 409


def test_task_idempotent_redelivery(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    job = ProcessingJob.objects.get(document_id=doc_id)
    result = process_document.apply(args=[str(job.id)]).get()
    assert result["status"] == "already_ready"
    assert Document.objects.get(id=doc_id).status == "READY"


def test_beat_expires_stale_pending_and_purges_tokens(client):
    intent = create_intent(client)
    doc = Document.objects.get(id=intent.data["document"]["id"])
    Document.objects.filter(id=doc.id).update(
        created_at=timezone.now() - timedelta(hours=48))
    assert expire_stale_pending_uploads.apply().get()["expired"] == 1
    assert Document.objects.get(id=doc.id).status == "FAILED"
    assert purge_expired_tokens.apply().get()["deleted"] >= 0
    doc.tokens.update(expires_at=timezone.now() - timedelta(minutes=1))
    assert purge_expired_tokens.apply().get()["deleted"] >= 1


def test_outbox_redispatch_safety_net(client, django_capture_on_commit_callbacks):
    # Simulate lost dispatch: create QUEUED doc + PENDING job without on_commit.
    from apps.documents.services import transition as svc_transition

    data = b"outbox safety net"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    doc = Document.objects.get(id=doc_id)
    doc.actual_size = len(data)
    doc.actual_sha256 = doc.declared_sha256
    doc.detected_content_type = "text/plain"
    doc.save()
    svc_transition(doc, DocumentStatus.QUEUED, reason="test")
    ProcessingJob.objects.create(document=doc)
    assert dispatch_pending_jobs.apply().get()["dispatched"] == 1
    assert Document.objects.get(id=doc_id).status == "READY"
