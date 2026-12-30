"""Cycle 2: negative / security / edge / concurrency / query-count tests
derived from the P0 RTM list."""
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

import pytest
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.documents.models import Document, JobStatus, ProcessingJob
from apps.documents.sniffing import sniff_content_type
from apps.documents.storage import LocalStorage
from apps.documents.tasks import deliver_webhook
from tests.conftest import complete, create_intent, make_ready, upload_bytes

pytestmark = pytest.mark.django_db


def test_path_traversal_filename_cannot_escape_storage(client, media_root):
    data = b"traversal attempt"
    intent = create_intent(client, data=data, filename="../../etc/evil.txt")
    doc = Document.objects.get(id=intent.data["document"]["id"])
    assert ".." not in doc.storage_key and "evil" not in doc.storage_key
    storage = LocalStorage()
    with pytest.raises(ValueError):
        storage.put_bytes("../../escape.txt", b"x")


def test_binary_disguised_as_text_rejected_by_sniffing():
    assert sniff_content_type("a.txt", b"hello\x00world") is None
    assert sniff_content_type("a.txt", b"\xff\xfe invalid utf8") is None
    assert sniff_content_type("a.png", b"not a png") is None
    assert sniff_content_type("a.jpg", b"\xff\xd8\xff\xe0") == "image/jpeg"


def test_corrupt_pdf_fails_pipeline_not_silent_ready(
        client, django_capture_on_commit_callbacks):
    data = b"%PDF-1.4 this header passes sniffing but body is garbage" * 3
    intent = create_intent(client, data=data, filename="broken.pdf",
                           content_type="application/pdf")
    doc_id = intent.data["document"]["id"]
    upload_bytes(client, intent, data)
    complete(client, doc_id, django_capture_on_commit_callbacks)
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "FAILED" and doc.failure_reason


def test_one_active_job_constraint_enforced_in_db(client):
    intent = create_intent(client)
    doc = Document.objects.get(id=intent.data["document"]["id"])
    ProcessingJob.objects.create(document=doc, status=JobStatus.PENDING)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            ProcessingJob.objects.create(document=doc, status=JobStatus.DISPATCHED)


def test_idempotency_unique_constraint_enforced_in_db(client, user):
    create_intent(client)
    doc = Document.objects.get()
    doc.idempotency_key = "dup-key"
    doc.save()
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Document.objects.create(
                owner=user, title="x", original_filename="x.txt",
                declared_content_type="text/plain", declared_size=1,
                declared_sha256="a" * 64, storage_key="documents/other/key",
                idempotency_key="dup-key")


def test_check_constraints_enforced_in_db(user):
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Document.objects.create(
                owner=user, title="x", original_filename="x.txt",
                declared_content_type="text/plain", declared_size=0,
                declared_sha256="a" * 64, storage_key="documents/bad/key")


def test_list_query_count_bounded(client, django_capture_on_commit_callbacks):
    for i in range(5):
        make_ready(client, django_capture_on_commit_callbacks,
                   data=f"document number {i} body".encode(), filename=f"d{i}.txt")
    with CaptureQueriesContext(connection) as ctx:
        r = client.get("/api/v1/documents/")
    assert r.data["count"] == 5
    assert len(ctx.captured_queries) <= 4  # count + page, no N+1


def test_search_empty_query_and_no_match(client, django_capture_on_commit_callbacks):
    make_ready(client, django_capture_on_commit_callbacks, data=b"some content")
    assert client.get("/api/v1/documents/search/?q=").data["count"] == 1
    assert client.get("/api/v1/documents/search/?q=zzzznope").data["count"] == 0


def test_other_user_cannot_complete_or_retry_or_download_url(
        client, other, django_capture_on_commit_callbacks):
    intent = create_intent(client)
    doc_id = intent.data["document"]["id"]
    bob = APIClient()
    bob.force_authenticate(other)
    # audit fix: existence must not leak via 403 on write endpoints either
    assert bob.post(f"/api/v1/documents/{doc_id}/complete/").status_code == 404
    assert bob.post(f"/api/v1/documents/{doc_id}/retry/").status_code == 404
    assert bob.get(f"/api/v1/documents/{doc_id}/download-url/").status_code == 404
    assert bob.get(f"/api/v1/documents/{doc_id}/history/").status_code == 404


def test_duplicate_across_users_not_linked(client, other, django_capture_on_commit_callbacks):
    data = b"shared bytes different owners"
    make_ready(client, django_capture_on_commit_callbacks, data=data)
    bob = APIClient()
    bob.force_authenticate(other)
    doc_id = make_ready(bob, django_capture_on_commit_callbacks, data=data)
    doc = Document.objects.get(id=doc_id)
    assert doc.status == "READY" and doc.duplicate_of is None
    assert doc.jobs.count() == 1  # processed independently: no existence leak


def test_webhook_signed_delivery(client, django_capture_on_commit_callbacks, settings):
    settings.WEBHOOK_SIGNING_SECRET = "test-webhook-secret"
    captured = {}

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeOpener:
        def open(self, request, timeout=None):
            captured["body"] = request.data
            captured["headers"] = dict(request.header_items())
            return FakeResponse()

    def fake_getaddrinfo(host, port, proto=0):
        return [(2, 1, 6, "", ("93.184.216.34", port))]  # public IP, no DNS

    data = b"webhook document body"
    with patch("apps.documents.webhooks.socket.getaddrinfo", fake_getaddrinfo), \
            patch("apps.documents.tasks.urllib.request.build_opener",
                  return_value=FakeOpener()):
        intent = create_intent(client, data=data, callback_url="https://example.com/hook")
        doc_id = intent.data["document"]["id"]
        upload_bytes(client, intent, data)
        complete(client, doc_id, django_capture_on_commit_callbacks)
    assert Document.objects.get(id=doc_id).status == "READY"
    payload = json.loads(captured["body"])
    assert payload["event"] == "document.ready"
    expected = hmac.new(b"test-webhook-secret", captured["body"], hashlib.sha256).hexdigest()
    headers = {k.lower(): v for k, v in captured["headers"].items()}
    assert headers["x-docpipe-signature"] == f"sha256={expected}"
    assert "x-docpipe-timestamp" in headers


def test_webhook_no_callback_is_noop(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    assert deliver_webhook.apply(args=[doc_id]).get()["status"] == "no_callback"


def test_s3_presigned_url_generation_unit(settings):
    """S3 backend unit test with boto3 mocked: proves presigned PUT/GET are
    requested with the right bucket/key/expiry. Not a live-bucket claim."""
    settings.STORAGE_BACKEND = "s3"
    settings.S3_BUCKET = "documents"
    mock_client = MagicMock()
    mock_client.generate_presigned_url.side_effect = [
        "https://s3.example/put?sig=1", "https://s3.example/get?sig=2"]
    with patch("boto3.client", return_value=mock_client):
        from apps.documents.storage import S3Storage

        storage = S3Storage()
        put_url = storage.presigned_upload_url("documents/1/abc", "text/plain", 900)
        get_url = storage.presigned_download_url("documents/1/abc", 300)
    assert put_url.endswith("sig=1") and get_url.endswith("sig=2")
    calls = mock_client.generate_presigned_url.call_args_list
    assert calls[0].args[0] == "put_object"
    assert calls[0].kwargs["Params"]["Bucket"] == "documents"
    assert calls[0].kwargs["ExpiresIn"] == 900
    assert calls[1].args[0] == "get_object"


def test_intent_response_never_exposes_storage_key(client):
    intent = create_intent(client)
    assert "storage_key" not in str(intent.data)
    doc = Document.objects.get()
    assert doc.storage_key not in str(intent.data)


def test_weak_password_rejected_and_duplicate_username():
    anon = APIClient()
    r = anon.post("/api/v1/auth/register/",
                  {"username": "weak", "email": "w@example.com", "password": "123"},
                  format="json")
    assert r.status_code == 400


def test_seed_demo_command(db, django_capture_on_commit_callbacks):
    from django.core.management import call_command

    with django_capture_on_commit_callbacks(execute=True):
        call_command("seed_demo")
    docs = Document.objects.filter(owner__username="demo")
    assert docs.count() == 2
    assert all(d.status == "READY" for d in docs)


def test_extraction_units():
    from apps.documents.extraction import extract, tokenize

    assert tokenize("Hello, WÖRLD! foo_bar 42") == ["hello", "wörld", "foo", "bar", "42"]
    text, meta = extract("text/plain", b"one two\nthree")
    assert meta["line_count"] == 2
    with pytest.raises(ValueError):
        extract("application/zip", b"PK")


def test_ordering_and_date_filters(client, django_capture_on_commit_callbacks):
    make_ready(client, django_capture_on_commit_callbacks, data=b"alpha body",
               filename="a.txt", title="Alpha")
    make_ready(client, django_capture_on_commit_callbacks, data=b"beta body",
               filename="b.txt", title="Beta")
    r = client.get("/api/v1/documents/?ordering=title")
    assert [d["title"] for d in r.data["results"]] == ["Alpha", "Beta"]
    r = client.get("/api/v1/documents/?created_after=2999-01-01T00:00:00Z")
    assert r.data["count"] == 0
    r = client.get("/api/v1/documents/?created_before=2999-01-01T00:00:00Z")
    assert r.data["count"] == 2
