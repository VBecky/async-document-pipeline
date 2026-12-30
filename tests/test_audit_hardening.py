"""Independent audit round: adversarial tests for holes found by trying to
break the first build. Each test names the attack it blocks."""
import hashlib
from unittest.mock import patch
from urllib.parse import urlparse

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.documents.models import Document, DocumentStatus, JobStatus, ProcessingJob
from apps.documents.services import InvalidTransition, transition
from apps.documents.storage import get_storage
from apps.documents.tasks import deliver_webhook, dispatch_pending_jobs, process_document
from apps.documents.tokens import issue_token
from tests.conftest import (
    complete,
    create_intent,
    intent_payload,
    make_ready,
    pdf_bytes,
    png_bytes,
    upload_bytes,
)

pytestmark = pytest.mark.django_db


def test_retry_cannot_bypass_checksum_verification(client, django_capture_on_commit_callbacks):
    intent = create_intent(client, data=b"declared bytes")
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, b"tampered bytez")  # same length, wrong hash
    assert complete(client, doc_id, django_capture_on_commit_callbacks).status_code == 422
    r = client.post(f"/api/v1/documents/{doc_id}/retry/")
    assert r.status_code == 409
    assert r.data["error"]["code"] == "verification_failed"
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "FAILED" and doc.jobs.count() == 0


def test_intent_replay_after_ready_gives_no_upload_url(client, django_capture_on_commit_callbacks):
    data = b"immutable ready bytes"
    headers = {"HTTP_IDEMPOTENCY_KEY": "replay-ready"}
    r1 = client.post("/api/v1/documents/upload-intent/", intent_payload(data=data),
                     format="json", **headers)
    doc_id = r1.data["document"]["id"]
    upload_bytes(client, r1, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    assert Document.objects.get(id=doc_id).status == "READY"
    r2 = client.post("/api/v1/documents/upload-intent/", intent_payload(data=data),
                     format="json", **headers)
    assert r2.status_code == 200 and r2.data["upload"] is None
    # even a manually issued upload token cannot overwrite a READY document
    doc = Document.objects.get(id=doc_id)
    token = issue_token(doc, "upload", 900)
    r = APIClient().put(f"/api/v1/documents/upload/{token}/", data=b"evil overwrite!!",
                        content_type="application/octet-stream")
    assert r.status_code == 409
    assert get_storage().get_bytes(doc.storage_key) == data


def test_idempotency_key_reuse_with_different_payload_is_409(client):
    headers = {"HTTP_IDEMPOTENCY_KEY": "same-key"}
    r1 = client.post("/api/v1/documents/upload-intent/",
                     intent_payload(data=b"first payload"), format="json", **headers)
    assert r1.status_code == 201
    r2 = client.post("/api/v1/documents/upload-intent/",
                     intent_payload(data=b"other payload!"), format="json", **headers)
    assert r2.status_code == 409
    assert r2.data["error"]["code"] == "idempotency_conflict"
    assert Document.objects.count() == 1


@override_settings(USER_MAX_DOCUMENTS=1)
def test_quota_uses_fresh_counts_not_stale_cache(client, user):
    assert client.get("/api/v1/documents/stats/").data["document_count"] == 0  # prime cache
    Document.objects.create(  # bypasses cache invalidation, as a race would
        owner=user, title="x", original_filename="x.txt", declared_content_type="text/plain",
        declared_size=1, declared_sha256="a" * 64, storage_key="documents/x/1")
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(data=b"second"), format="json")
    assert r.status_code == 400 and "quota" in str(r.data).lower()


@pytest.mark.parametrize("url", [
    "https://127.0.0.1/hook", "https://10.0.0.5/hook", "https://169.254.169.254/latest",
    "https://[::1]/hook", "https://localhost/hook", "http://example.com/hook",
    "https://user:pass@example.com/hook", "https://example.com/hook#frag",
])
def test_callback_url_ssrf_rejected_at_intent(client, url):
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(callback_url=url), format="json")
    assert r.status_code == 400, url


def test_callback_domain_resolving_to_private_ip_rejected(client):
    def fake(host, port, proto=0):
        return [(2, 1, 6, "", ("192.168.1.10", port))]
    with patch("apps.documents.webhooks.socket.getaddrinfo", fake):
        r = client.post("/api/v1/documents/upload-intent/",
                        intent_payload(callback_url="https://evil.example.com/hook"),
                        format="json")
    assert r.status_code == 400


def test_webhook_delivery_blocked_for_private_callback(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    Document.objects.filter(id=doc_id).update(callback_url="https://127.0.0.1:8000/admin")
    with patch("apps.documents.tasks.urllib.request.build_opener") as opener:
        result = deliver_webhook.apply(args=[doc_id]).get()
    assert result["status"] == "blocked_unsafe_callback"
    opener.assert_not_called()


def test_download_token_after_delete_is_dead(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    path = urlparse(client.get(f"/api/v1/documents/{doc_id}/download-url/")
                    .data["download_url"]).path
    assert client.delete(f"/api/v1/documents/{doc_id}/").status_code == 204
    assert APIClient().get(path).status_code == 403


def test_download_token_not_burned_while_not_ready(client, django_capture_on_commit_callbacks):
    data = b"pending then ready"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    doc = Document.objects.get(id=doc_id)
    token = issue_token(doc, "download", 900)
    assert APIClient().get(f"/api/v1/documents/download/{token}/").status_code == 409
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    r = APIClient().get(f"/api/v1/documents/download/{token}/")
    assert r.status_code == 200
    assert b"".join(r.streaming_content) == data


def test_new_token_revokes_previous_unused_token(client):
    intent = create_intent(client, data=b"revoke me please")
    doc = Document.objects.get(id=intent.data["document"]["id"])
    old_path = urlparse(intent.data["upload"]["url"]).path
    issue_token(doc, "upload", 900)
    r = APIClient().put(old_path, data=b"revoke me please",
                        content_type="application/octet-stream")
    assert r.status_code == 403


def test_large_upload_over_2p5mb_streams_and_processes(client, django_capture_on_commit_callbacks):
    data = b"word " * 700_000  # 3.5 MB, above Django's default memory cap
    doc_id = make_ready(client, django_capture_on_commit_callbacks, data=data)
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "READY" and doc.word_count == 700_000


@override_settings(MAX_EXTRACTED_TEXT_CHARS=1000)
def test_extracted_text_capped_and_flagged(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks, data=b"x" * 5000)
    doc = Document.objects.get(id=doc_id)
    assert len(doc.extracted_text) == 1000
    assert doc.metadata["extracted_text_truncated"] is True
    assert doc.metadata["extracted_chars"] == 5000


def test_pdf_with_trailing_payload_dead_letters_without_retries(
        client, django_capture_on_commit_callbacks):
    data = pdf_bytes() + b"<script>alert(1)</script>"
    intent = create_intent(client, data=data, filename="doc.pdf",
                           content_type="application/pdf")
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "FAILED" and doc.retry_count == 1  # non-retryable
    assert doc.jobs.get().attempts == 1 and doc.jobs.get().status == "DEAD"


def test_png_polyglot_trailing_payload_rejected(client, django_capture_on_commit_callbacks):
    data = png_bytes() + b"<?php system($_GET['c']); ?>"
    intent = create_intent(client, data=data, filename="pic.png", content_type="image/png")
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    assert Document.objects.get(id=doc_id).status == "FAILED"


@override_settings(MAX_IMAGE_PIXELS=10)
def test_image_pixel_bomb_cap(client, django_capture_on_commit_callbacks):
    data = png_bytes(7, 5)  # 35 pixels > cap 10
    intent = create_intent(client, data=data, filename="pic.png", content_type="image/png")
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    assert Document.objects.get(id=doc_id).status == "FAILED"


@override_settings(MAX_PDF_PAGES=1)
def test_pdf_page_cap(client, django_capture_on_commit_callbacks):
    data = pdf_bytes()  # 2 pages
    intent = create_intent(client, data=data, filename="doc.pdf",
                           content_type="application/pdf")
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    assert Document.objects.get(id=doc_id).status == "FAILED"


def test_invalid_utf8_beyond_sniff_head_fails_once(client, django_capture_on_commit_callbacks):
    data = b"a" * 9000 + b"\xff\xfe"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "FAILED" and doc.jobs.get().attempts == 1


def test_utf8_char_split_at_sniff_boundary_is_accepted(client, django_capture_on_commit_callbacks):
    data = b"a" * 8191 + "é".encode() + b" tail"
    doc_id = make_ready(client, django_capture_on_commit_callbacks, data=data)
    assert Document.objects.get(id=doc_id).status == "READY"


def test_search_bad_filters_are_400_not_500(client):
    assert client.get("/api/v1/documents/?created_after=not-a-date").status_code == 400
    assert client.get("/api/v1/documents/?content_type=text/html").status_code == 400
    assert client.get("/api/v1/documents/?ordering=owner__password").status_code == 200
    assert client.get("/api/v1/documents/search/?q=" + "word " * 500).status_code == 200


def test_search_wildcards_do_not_leak_other_users(
        client, other, django_capture_on_commit_callbacks):
    make_ready(client, django_capture_on_commit_callbacks, data=b"alice secret zebra")
    bob = APIClient()
    bob.force_authenticate(other)
    for q in ("%", "_", "zebra", "%25"):
        assert bob.get(f"/api/v1/documents/search/?q={q}").data["count"] == 0, q
    assert bob.get("/api/v1/documents/stats/").data["document_count"] == 0


def test_staff_read_all_but_never_write(client, staff, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    admin = APIClient()
    admin.force_authenticate(staff)
    assert admin.get(f"/api/v1/documents/{doc_id}/download-url/").status_code == 200
    assert admin.post(f"/api/v1/documents/{doc_id}/complete/").status_code == 403
    assert admin.post(f"/api/v1/documents/{doc_id}/retry/").status_code == 403
    assert admin.get("/api/v1/documents/stats/").data["document_count"] == 0


def test_download_filename_header_injection_neutralised(client, django_capture_on_commit_callbacks):
    data = b"header injection attempt"
    doc_id = make_ready(client, django_capture_on_commit_callbacks, data=data,
                        filename='evil"\r\nSet-Cookie: pwned.txt')
    path = urlparse(client.get(f"/api/v1/documents/{doc_id}/download-url/")
                    .data["download_url"]).path
    r = APIClient().get(path)
    disposition = r.headers["Content-Disposition"]
    assert "\r" not in disposition and "\n" not in disposition
    assert disposition.count('"') == 2 and "Set-Cookie:" not in disposition


def test_request_id_header_injection_replaced(client):
    r = client.get("/api/v1/documents/", HTTP_X_REQUEST_ID="bad id with spaces " * 10)
    assert " " not in r.headers["X-Request-ID"]
    assert len(r.headers["X-Request-ID"]) <= 64


def test_delete_while_processing_does_not_crash_worker(client, django_capture_on_commit_callbacks,
                                                       monkeypatch):
    import apps.documents.tasks as tasks
    real_extract = tasks.extract

    def deleting_extract(content_type, data):
        Document.objects.all().delete()
        return real_extract(content_type, data)

    monkeypatch.setattr(tasks, "extract", deleting_extract)
    data = b"deleted mid flight"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    r = complete(client, doc_id, django_capture_on_commit_callbacks)
    assert r.status_code in (200, 202)
    assert not Document.objects.filter(id=doc_id).exists()


def test_double_dispatch_claim_does_not_double_process(client):
    intent = create_intent(client, data=b"claimed already")
    doc = Document.objects.get(id=intent.data["document"]["id"])
    transition(doc, DocumentStatus.QUEUED, reason="test")
    job = ProcessingJob.objects.create(document=doc, status=JobStatus.DISPATCHED, attempts=1)
    transition(doc, DocumentStatus.PROCESSING, reason="test")
    result = process_document.apply(args=[str(job.id)]).get()
    assert result["status"] == "already_processing"
    assert ProcessingJob.objects.get(id=job.id).attempts == 1


def test_dispatch_pending_cleans_terminal_jobs(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    doc = Document.objects.get(id=doc_id)
    Document.objects.filter(id=doc_id).update(status=DocumentStatus.FAILED)
    job = ProcessingJob.objects.create(document=doc, status=JobStatus.PENDING)
    result = dispatch_pending_jobs.apply().get()
    assert result["dispatched"] == 0
    assert ProcessingJob.objects.get(id=job.id).status == JobStatus.DEAD


def test_redelivery_marks_pending_job_done(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    job = ProcessingJob.objects.create(document_id=doc_id, status=JobStatus.PENDING)
    assert process_document.apply(args=[str(job.id)]).get()["status"] == "already_ready"
    assert ProcessingJob.objects.get(id=job.id).status == JobStatus.DONE


def test_transition_conditional_update_loses_race_safely(client):
    intent = create_intent(client)
    doc = Document.objects.get(id=intent.data["document"]["id"])
    Document.objects.filter(id=doc.id).update(status=DocumentStatus.QUEUED)
    with pytest.raises(InvalidTransition):
        transition(doc, DocumentStatus.QUEUED)  # stale in-memory state


def test_duplicate_email_and_tampered_access_token(client, user):
    anon = APIClient()
    r = anon.post("/api/v1/auth/register/",
                  {"username": "alice2", "email": "ALICE@example.com",
                   "password": "another-password-123"}, format="json")
    assert r.status_code == 400
    login = anon.post("/api/v1/auth/login/",
                      {"username": "alice", "password": "alice-password-123"}, format="json")
    tampered = login.data["access"][:-3] + "abc"
    assert anon.get("/api/v1/documents/",
                    HTTP_AUTHORIZATION=f"Bearer {tampered}").status_code == 401


@override_settings(MANUAL_RETRY_MAX_FAILURES=3)
def test_manual_retry_cap(client, django_capture_on_commit_callbacks):
    intent = create_intent(client, data=b"retry capped doc")
    doc_id = intent.data["document"]["id"]
    Document.objects.filter(id=doc_id).update(status=DocumentStatus.FAILED, retry_count=3)
    r = client.post(f"/api/v1/documents/{doc_id}/retry/")
    assert r.status_code == 409 and r.data["error"]["code"] == "retry_exhausted"


def test_uppercase_declared_sha256_accepted(client, django_capture_on_commit_callbacks):
    data = b"uppercase hash doc"
    payload = intent_payload(data=data)
    payload["sha256"] = hashlib.sha256(data).hexdigest().upper()
    r = client.post("/api/v1/documents/upload-intent/", payload, format="json")
    assert r.status_code == 201
    doc_id = r.data["document"]["id"]
    upload_bytes(client, r, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    assert Document.objects.get(id=doc_id).status == "READY"


def test_search_throttle_enforced(client, monkeypatch):
    from django.core.cache import cache
    from rest_framework.throttling import ScopedRateThrottle
    cache.clear()
    monkeypatch.setitem(ScopedRateThrottle.THROTTLE_RATES, "search", "2/hour")
    assert client.get("/api/v1/documents/search/?q=a").status_code == 200
    assert client.get("/api/v1/documents/search/?q=a").status_code == 200
    assert client.get("/api/v1/documents/search/?q=a").status_code == 429
    cache.clear()


def test_expire_stale_upload_removes_object_and_revokes_token(client):
    from datetime import timedelta

    from django.utils import timezone

    from apps.documents.tasks import expire_stale_pending_uploads
    data = b"stale uploaded bytes"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    doc = Document.objects.get(id=doc_id)
    assert get_storage().exists(doc.storage_key)
    Document.objects.filter(id=doc_id).update(
        created_at=timezone.now() - timedelta(hours=48))
    assert expire_stale_pending_uploads.apply().get()["expired"] == 1
    assert not get_storage().exists(doc.storage_key)
    token = issue_token(Document.objects.get(id=doc_id), "upload", 900)
    r = APIClient().put(f"/api/v1/documents/upload/{token}/", data=data,
                        content_type="application/octet-stream")
    assert r.status_code == 409  # FAILED document accepts no upload
