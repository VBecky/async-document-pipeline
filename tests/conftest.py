import hashlib
import io
from urllib.parse import urlparse

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient


@pytest.fixture(autouse=True)
def media_root(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.STORAGE_BACKEND = "local"
    return settings.MEDIA_ROOT


@pytest.fixture
def user(db):
    return get_user_model().objects.create_user(
        username="alice", email="alice@example.com", password="alice-password-123")


@pytest.fixture
def other(db):
    return get_user_model().objects.create_user(
        username="bob", email="bob@example.com", password="bob-password-123")


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_user(
        username="admin1", email="admin@example.com", password="admin-password-123",
        is_staff=True)


@pytest.fixture
def client(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


def intent_payload(filename="notes.txt", content_type="text/plain", data=b"hello async world\n",
                   **extra):
    payload = {"filename": filename, "content_type": content_type, "size": len(data),
               "sha256": hashlib.sha256(data).hexdigest()}
    payload.update(extra)
    return payload


def create_intent(client, data=b"hello async world\n", **kwargs):
    response = client.post("/api/v1/documents/upload-intent/",
                           intent_payload(data=data, **kwargs), format="json")
    assert response.status_code in (200, 201), response.content
    return response


def upload_bytes(client, intent_response, data):
    url = urlparse(intent_response.data["upload"]["url"]).path
    anon = APIClient()
    return anon.put(url, data=data, content_type="application/octet-stream")


def complete(client, document_id, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        return client.post(f"/api/v1/documents/{document_id}/complete/")


def make_ready(client, django_capture_on_commit_callbacks, data=b"hello async world\n", **kwargs):
    intent = create_intent(client, data=data, **kwargs)
    doc_id = intent.data["document"]["id"]
    assert upload_bytes(client, intent, data).status_code == 200
    response = complete(client, doc_id, django_capture_on_commit_callbacks)
    assert response.status_code in (200, 202), response.content
    return doc_id


def png_bytes(width=4, height=3):
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(10, 20, 30)).save(buf, format="PNG")
    return buf.getvalue()


def pdf_bytes():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()
