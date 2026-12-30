import hashlib

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.documents.models import Document
from tests.conftest import complete, create_intent, intent_payload, make_ready, upload_bytes

pytestmark = pytest.mark.django_db


def test_register_login_me_and_refresh_rotation(client, user):
    anon = APIClient()
    r = anon.post("/api/v1/auth/register/",
                  {"username": "carol", "email": "c@example.com",
                   "password": "carol-password-123"}, format="json")
    assert r.status_code == 201
    r = anon.post("/api/v1/auth/login/",
                  {"username": "carol", "password": "carol-password-123"}, format="json")
    assert r.status_code == 200 and r.data["access"] and r.data["refresh"]
    old_refresh = r.data["refresh"]
    r2 = anon.post("/api/v1/auth/refresh/", {"refresh": old_refresh}, format="json")
    assert r2.status_code == 200
    # rotated refresh is blacklisted: replaying the old one fails
    r3 = anon.post("/api/v1/auth/refresh/", {"refresh": old_refresh}, format="json")
    assert r3.status_code == 401
    assert client.get("/api/v1/auth/me/").data["username"] == "alice"


def test_unauthenticated_rejected():
    assert APIClient().get("/api/v1/documents/").status_code == 401


def test_intent_rejects_disallowed_type(client):
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(filename="evil.exe",
                                   content_type="application/octet-stream"), format="json")
    assert r.status_code == 400


def test_intent_rejects_extension_type_mismatch(client):
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(filename="notes.txt", content_type="application/pdf"),
                    format="json")
    assert r.status_code == 400


def test_intent_rejects_oversize_and_bad_checksum(client):
    data = b"x" * 10
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(data=data, size=10**9), format="json")
    assert r.status_code == 400
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(data=data, sha256="not-hex"), format="json")
    assert r.status_code == 400
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(data=data, size=0), format="json")
    assert r.status_code == 400


@override_settings(USER_MAX_DOCUMENTS=1)
def test_quota_document_count(client):
    create_intent(client)
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(data=b"second doc"), format="json")
    assert r.status_code == 400
    assert "quota" in str(r.data).lower()


@override_settings(USER_MAX_STORAGE_BYTES=20)
def test_quota_storage_bytes(client):
    r = client.post("/api/v1/documents/upload-intent/",
                    intent_payload(data=b"x" * 21), format="json")
    assert r.status_code == 400


def test_idempotency_key_replay_returns_same_document(client):
    headers = {"HTTP_IDEMPOTENCY_KEY": "intent-123"}
    r1 = client.post("/api/v1/documents/upload-intent/", intent_payload(),
                     format="json", **headers)
    r2 = client.post("/api/v1/documents/upload-intent/", intent_payload(),
                     format="json", **headers)
    assert r1.status_code == 201 and r2.status_code == 200
    assert r1.data["document"]["id"] == r2.data["document"]["id"]
    assert Document.objects.count() == 1


def test_full_flow_ready_with_text_metadata_history(
        client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks,
                        data=b"hello async world\nsecond line here\n")
    detail = client.get(f"/api/v1/documents/{doc_id}/")
    assert detail.data["status"] == "READY"
    assert "hello async world" in detail.data["extracted_text"]
    assert detail.data["word_count"] == 6
    assert detail.data["metadata"]["line_count"] == 2
    assert detail.data["actual_sha256"] == hashlib.sha256(
        b"hello async world\nsecond line here\n").hexdigest()
    assert "storage_key" not in detail.data
    history = client.get(f"/api/v1/documents/{doc_id}/history/").data
    assert [h["to_status"] for h in history] == [
        "PENDING_UPLOAD", "QUEUED", "PROCESSING", "READY"]
    jobs = client.get(f"/api/v1/documents/{doc_id}/jobs/").data
    assert jobs[0]["status"] == "DONE" and jobs[0]["attempts"] == 1


def test_checksum_mismatch_fails_document(client, django_capture_on_commit_callbacks):
    data = b"declared bytes"
    intent = create_intent(client, data=data)
    doc_id = intent.data["document"]["id"]
    assert upload_bytes(client, intent, b"tampered bytez").status_code == 200  # same length
    r = complete(client, doc_id, django_capture_on_commit_callbacks)
    assert r.status_code == 422
    assert Document.objects.get(id=doc_id).status == "FAILED"
    assert "SHA-256" in Document.objects.get(id=doc_id).failure_reason


def test_size_mismatch_fails_document(client, django_capture_on_commit_callbacks):
    intent = create_intent(client, data=b"12345")
    doc_id = intent.data["document"]["id"]
    # audit fix: PUT larger than declared is 413 and does not burn the token
    assert upload_bytes(client, intent, b"1234567").status_code == 413
    assert upload_bytes(client, intent, b"12345").status_code == 200
    # completion still verifies size for objects written outside the signed
    # endpoint (e.g. S3 presigned PUT): shrink the stored object directly
    from apps.documents.storage import get_storage
    get_storage().put_bytes(Document.objects.get(id=doc_id).storage_key, b"123")
    r = complete(client, doc_id, django_capture_on_commit_callbacks)
    assert r.status_code == 422
    assert Document.objects.get(id=doc_id).status == "FAILED"


def test_magic_byte_mismatch_rejected(client, django_capture_on_commit_callbacks):
    fake_pdf = b"this is not a pdf at all"
    intent = create_intent(client, data=fake_pdf, filename="doc.pdf",
                           content_type="application/pdf")
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, fake_pdf)
    r = complete(client, doc_id, django_capture_on_commit_callbacks)
    assert r.status_code == 422
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "FAILED" and "do not match" in doc.failure_reason


def test_complete_without_upload_is_422(client, django_capture_on_commit_callbacks):
    intent = create_intent(client)
    doc_id = intent.data["document"]["id"]
    r = complete(client, doc_id, django_capture_on_commit_callbacks)
    assert r.status_code == 422
    assert r.data["error"]["code"] == "object_missing"
    assert Document.objects.get(id=doc_id).status == "PENDING_UPLOAD"


def test_double_complete_rejected(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    r = complete(client, doc_id, django_capture_on_commit_callbacks)
    assert r.status_code == 422


def test_duplicate_same_owner_not_reprocessed(client, django_capture_on_commit_callbacks):
    data = b"duplicate content here"
    first = make_ready(client, django_capture_on_commit_callbacks, data=data)
    intent = create_intent(client, data=data, filename="copy.txt")
    second = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    with django_capture_on_commit_callbacks(execute=True):
        r = client.post(f"/api/v1/documents/{second}/complete/")
    assert r.status_code == 200
    doc = Document.objects.get(id=second)
    assert doc.status == "READY"
    assert str(doc.duplicate_of_id) == first
    assert doc.jobs.count() == 0  # never queued
    assert doc.extracted_text == "duplicate content here"
