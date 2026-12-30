from urllib.parse import urlparse

import pytest
from rest_framework.test import APIClient

from apps.documents.models import Document
from apps.documents.storage import get_storage
from apps.documents.tokens import issue_token
from tests.conftest import create_intent, make_ready

pytestmark = pytest.mark.django_db


def seed_docs(client, cb):
    make_ready(client, cb, data=b"python django async workers guide",
               filename="a.txt", title="Django Guide")
    make_ready(client, cb, data=b"cooking recipes and kitchen tips",
               filename="b.txt", title="Recipes")
    make_ready(client, cb, data=b"django rest framework pagination",
               filename="c.txt", title="DRF Notes")


def test_search_finds_and_excludes(client, django_capture_on_commit_callbacks):
    seed_docs(client, django_capture_on_commit_callbacks)
    r = client.get("/api/v1/documents/search/?q=django")
    titles = [d["title"] for d in r.data["results"]]
    assert set(titles) == {"Django Guide", "DRF Notes"}
    assert r.data["search"]["engine"] == "token_fallback"  # SQLite honestly labelled


def test_search_title_match_ranks_first(client, django_capture_on_commit_callbacks):
    make_ready(client, django_capture_on_commit_callbacks,
               data=b"body mentions zebra once", filename="x.txt", title="Plain")
    make_ready(client, django_capture_on_commit_callbacks,
               data=b"unrelated body", filename="y.txt", title="Zebra Handbook")
    r = client.get("/api/v1/documents/search/?q=zebra")
    assert r.data["results"][0]["title"] == "Zebra Handbook"


def test_search_filters_and_pagination(client, django_capture_on_commit_callbacks):
    seed_docs(client, django_capture_on_commit_callbacks)
    create_intent(client, data=b"still pending")
    r = client.get("/api/v1/documents/search/?status=READY&page_size=2")
    assert r.data["count"] == 3 and len(r.data["results"]) == 2 and r.data["next"]
    r = client.get("/api/v1/documents/?status=PENDING_UPLOAD")
    assert r.data["count"] == 1
    r = client.get("/api/v1/documents/?content_type=text/plain")
    assert r.data["count"] == 4
    assert client.get("/api/v1/documents/?status=NOPE").status_code == 400


def test_owner_isolation_404_and_staff_readonly(
        client, other, staff, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    bob = APIClient()
    bob.force_authenticate(other)
    assert bob.get(f"/api/v1/documents/{doc_id}/").status_code == 404
    assert bob.get("/api/v1/documents/").data["count"] == 0
    assert bob.delete(f"/api/v1/documents/{doc_id}/").status_code == 404  # no existence leak
    admin = APIClient()
    admin.force_authenticate(staff)
    assert admin.get(f"/api/v1/documents/{doc_id}/").status_code == 200
    assert admin.delete(f"/api/v1/documents/{doc_id}/").status_code == 403


def test_signed_download_flow_single_use(client, django_capture_on_commit_callbacks):
    data = b"downloadable content"
    doc_id = make_ready(client, django_capture_on_commit_callbacks, data=data)
    r = client.get(f"/api/v1/documents/{doc_id}/download-url/")
    assert r.status_code == 200 and r.data["expires_in_seconds"] == 300
    path = urlparse(r.data["download_url"]).path
    anon = APIClient()
    download = anon.get(path)
    assert download.status_code == 200
    assert b"".join(download.streaming_content) == data
    assert anon.get(path).status_code == 403  # single-use


def test_download_not_ready_409_and_expired_token(client):
    intent = create_intent(client)
    doc_id = intent.data["document"]["id"]
    assert client.get(f"/api/v1/documents/{doc_id}/download-url/").status_code == 409
    doc = Document.objects.get(id=doc_id)
    token = issue_token(doc, "download", ttl_seconds=-5)
    assert APIClient().get(f"/api/v1/documents/download/{token}/").status_code == 403


def test_delete_removes_record_and_object(client, django_capture_on_commit_callbacks):
    doc_id = make_ready(client, django_capture_on_commit_callbacks)
    key = Document.objects.get(id=doc_id).storage_key
    assert get_storage().exists(key)
    assert client.delete(f"/api/v1/documents/{doc_id}/").status_code == 204
    assert not Document.objects.filter(id=doc_id).exists()
    assert not get_storage().exists(key)
    assert client.get(f"/api/v1/documents/{doc_id}/").status_code == 404


def test_stats_and_cache_invalidation(client, django_capture_on_commit_callbacks):
    assert client.get("/api/v1/documents/stats/").data["document_count"] == 0
    make_ready(client, django_capture_on_commit_callbacks, data=b"stats doc")
    stats = client.get("/api/v1/documents/stats/").data
    assert stats["document_count"] == 1
    assert stats["by_status"] == {"READY": 1}
    assert stats["limits"]["max_upload_bytes"] > 0


def test_health_and_openapi_and_request_id(client):
    anon = APIClient()
    assert anon.get("/health/live/").status_code == 200
    ready = anon.get("/health/ready/")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
    schema = anon.get("/api/schema/")
    assert schema.status_code == 200
    assert b"upload-intent" in schema.content
    r = client.get("/api/v1/documents/", HTTP_X_REQUEST_ID="req-abc-123")
    assert r.headers["X-Request-ID"] == "req-abc-123"


def test_structured_error_shape(client):
    r = client.get("/api/v1/documents/?status=NOPE")
    assert r.status_code == 400
    assert "error" in r.data and "code" in r.data["error"]
    assert "request_id" in r.data
