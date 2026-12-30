import hashlib
import logging
import uuid

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import (
    ALLOWED_TRANSITIONS,
    Document,
    DocumentStatus,
    ProcessingJob,
    StatusHistory,
)
from .sniffing import declared_type_allowed, sniff_content_type
from .storage import ObjectNotFound, get_storage
from .webhooks import UnsafeCallbackUrl, validate_callback_url

logger = logging.getLogger("docpipe.services")


class InvalidTransition(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


class CompletionRejected(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def transition(document, to_status, reason="", actor="system"):
    """The only way status changes. Rejects anything outside the state machine."""
    to_status = DocumentStatus(to_status)
    if to_status not in ALLOWED_TRANSITIONS[DocumentStatus(document.status)]:
        raise InvalidTransition(f"{document.status} -> {to_status} is not allowed")
    from_status = document.status
    ready_at = timezone.now() if to_status == DocumentStatus.READY else document.ready_at
    # Conditional UPDATE: a concurrent transition that already moved the row
    # makes this fail instead of silently overwriting its state/history.
    updated = Document.objects.filter(id=document.id, status=from_status).update(
        status=to_status, ready_at=ready_at, updated_at=timezone.now())
    if updated == 0:
        raise InvalidTransition(f"{from_status} -> {to_status} lost a concurrent race")
    document.status = to_status
    document.ready_at = ready_at
    StatusHistory.objects.create(document=document, from_status=from_status,
                                 to_status=to_status, reason=reason[:500], actor=actor)
    invalidate_stats(document.owner_id)
    logger.info("document=%s %s->%s (%s)", document.id, from_status, to_status, reason)
    return document


def stats_cache_key(owner_id):
    return f"doc-stats:{owner_id}"


def invalidate_stats(owner_id):
    cache.delete(stats_cache_key(owner_id))


def user_stats(owner):
    cached = cache.get(stats_cache_key(owner.id))
    if cached is not None:
        return cached
    agg = Document.objects.filter(owner=owner).aggregate(
        document_count=Count("id"), storage_bytes=Sum("declared_size"))
    by_status = dict(Document.objects.filter(owner=owner)
                     .values_list("status").annotate(n=Count("id")))
    result = {"document_count": agg["document_count"] or 0,
              "storage_bytes": agg["storage_bytes"] or 0,
              "by_status": by_status,
              "limits": {"max_documents": settings.USER_MAX_DOCUMENTS,
                         "max_storage_bytes": settings.USER_MAX_STORAGE_BYTES,
                         "max_upload_bytes": settings.MAX_UPLOAD_BYTES}}
    cache.set(stats_cache_key(owner.id), result, timeout=300)
    return result


def create_upload_intent(owner, *, title, filename, content_type, size, sha256,
                         idempotency_key="", callback_url=""):
    """Validate the declaration + quotas, create the PENDING_UPLOAD row.
    Returns (document, created). Idempotency-Key replay with the SAME payload
    returns the original; replay with a DIFFERENT payload is a 409 conflict,
    never a silent substitution. Quota is checked on fresh aggregates under
    a lock on the owner row, not on the cached stats snapshot."""
    if size <= 0:
        raise ValidationError({"size": "Size must be positive."})
    if size > settings.MAX_UPLOAD_BYTES:
        raise ValidationError({"size": f"File exceeds max upload size "
                                       f"{settings.MAX_UPLOAD_BYTES} bytes."})
    if not declared_type_allowed(filename, content_type):
        raise ValidationError({"content_type": "File type not allowed. Allowed: "
                                               "pdf, txt, md, png, jpg."})
    if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256.lower()):
        raise ValidationError({"sha256": "Must be a 64-character hex SHA-256 digest."})
    try:
        validate_callback_url(callback_url)
    except UnsafeCallbackUrl as exc:
        raise ValidationError({"callback_url": str(exc)}) from exc
    from django.contrib.auth import get_user_model

    try:
        with transaction.atomic():
            # Serialise intent creation per owner so concurrent intents
            # cannot both pass the quota check.
            get_user_model().objects.select_for_update().get(id=owner.id)
            if idempotency_key:
                existing = Document.objects.filter(
                    owner=owner, idempotency_key=idempotency_key).first()
                if existing:
                    same = (existing.original_filename == filename
                            and existing.declared_content_type == content_type
                            and existing.declared_size == size
                            and existing.declared_sha256 == sha256.lower()
                            and existing.callback_url == callback_url
                            and (not title or existing.title == title))
                    if not same:
                        raise IdempotencyConflict(
                            "Idempotency-Key was already used with a different payload.")
                    return existing, False
            agg = Document.objects.filter(owner=owner).aggregate(
                n=Count("id"), total=Sum("declared_size"))
            if (agg["n"] or 0) >= settings.USER_MAX_DOCUMENTS:
                raise ValidationError({"quota": "Document count quota exceeded."})
            if (agg["total"] or 0) + size > settings.USER_MAX_STORAGE_BYTES:
                raise ValidationError({"quota": "Storage quota exceeded."})
            document = Document.objects.create(
                owner=owner, title=title or filename, original_filename=filename,
                declared_content_type=content_type, declared_size=size,
                declared_sha256=sha256.lower(),
                storage_key=f"documents/{owner.id}/{uuid.uuid4().hex}",
                idempotency_key=idempotency_key, callback_url=callback_url)
            StatusHistory.objects.create(document=document, from_status="",
                                         to_status=DocumentStatus.PENDING_UPLOAD,
                                         reason="upload intent created", actor=str(owner.id))
    except IntegrityError:
        return Document.objects.get(owner=owner, idempotency_key=idempotency_key), False
    invalidate_stats(owner.id)
    return document, True


def _enqueue_job(document):
    """Outbox: job row in the caller's transaction, dispatch on commit."""
    job = ProcessingJob.objects.create(document=document)
    transaction.on_commit(lambda: dispatch_job(job.id))
    return job


def dispatch_job(job_id):
    from .tasks import process_document

    result = process_document.delay(str(job_id))
    ProcessingJob.objects.filter(id=job_id).update(celery_task_id=result.id or "")
    return result


def complete_upload(document, actor="system"):
    """Verify the stored object against the declaration, then queue processing
    (or short-circuit as a duplicate). Mismatches fail the document terminally."""
    storage = get_storage()
    with transaction.atomic():
        document = Document.objects.select_for_update().get(id=document.id)
        if document.status != DocumentStatus.PENDING_UPLOAD:
            raise CompletionRejected("invalid_state",
                                     f"Document is {document.status}, not PENDING_UPLOAD.")
        try:
            actual_size = storage.size(document.storage_key)
            data_head = storage.get_head(document.storage_key, 8192)
            actual_sha = storage.sha256(document.storage_key)
        except ObjectNotFound as exc:
            raise CompletionRejected("object_missing",
                                     "Uploaded object not found in storage.") from exc
        detected = sniff_content_type(document.original_filename, data_head)
        problem = None
        if actual_size != document.declared_size:
            problem = ("size_mismatch",
                       f"Declared {document.declared_size} bytes, stored {actual_size}.")
        elif actual_sha != document.declared_sha256:
            problem = ("checksum_mismatch", "SHA-256 of stored object does not match declaration.")
        elif detected is None:
            problem = ("content_type_mismatch",
                       "File bytes do not match the declared file type.")
        document.actual_size = actual_size
        document.actual_sha256 = actual_sha
        document.detected_content_type = detected or ""
        document.save(update_fields=["actual_size", "actual_sha256",
                                     "detected_content_type", "updated_at"])
        if problem:
            document.failure_reason = problem[1]
            document.save(update_fields=["failure_reason", "updated_at"])
            transition(document, DocumentStatus.FAILED, reason=problem[0], actor=actor)
            return document
        duplicate = (Document.objects.filter(owner=document.owner, actual_sha256=actual_sha,
                                             status=DocumentStatus.READY)
                     .exclude(id=document.id).order_by("created_at").first())
        if duplicate:
            document.duplicate_of = duplicate
            document.extracted_text = duplicate.extracted_text
            document.metadata = duplicate.metadata
            document.word_count = duplicate.word_count
            document.save(update_fields=["duplicate_of", "extracted_text", "metadata",
                                         "word_count", "updated_at"])
            transition(document, DocumentStatus.READY,
                       reason=f"duplicate of {duplicate.id}; not reprocessed", actor=actor)
            update_search_vector(document)
            _maybe_webhook(document)
            return document
        transition(document, DocumentStatus.QUEUED, reason="upload verified", actor=actor)
        _enqueue_job(document)
        return document


def retry_document(document, actor="system"):
    """Manual retry re-verifies the stored object first: a document that
    FAILED completion (checksum/size/type mismatch) must never reach the
    pipeline by retrying around verification."""
    storage = get_storage()
    with transaction.atomic():
        document = Document.objects.select_for_update().get(id=document.id)
        if document.status != DocumentStatus.FAILED:
            raise InvalidTransition(f"{document.status} -> QUEUED is not allowed")
        if document.retry_count >= settings.MANUAL_RETRY_MAX_FAILURES:
            raise CompletionRejected("retry_exhausted",
                                     "Manual retry limit reached for this document.")
        try:
            actual_size = storage.size(document.storage_key)
            actual_sha = storage.sha256(document.storage_key)
            detected = sniff_content_type(document.original_filename,
                                          storage.get_head(document.storage_key, 8192))
        except ObjectNotFound as exc:
            raise CompletionRejected("object_missing",
                                     "Uploaded object not found in storage.") from exc
        if (actual_size != document.declared_size
                or actual_sha != document.declared_sha256 or detected is None):
            raise CompletionRejected(
                "verification_failed",
                "Stored object does not match the declaration; retry refused.")
        document.actual_size, document.actual_sha256 = actual_size, actual_sha
        document.detected_content_type = detected
        document.failure_reason = ""
        document.save(update_fields=["actual_size", "actual_sha256",
                                     "detected_content_type", "failure_reason",
                                     "updated_at"])
        transition(document, DocumentStatus.QUEUED, reason="manual retry", actor=actor)
        _enqueue_job(document)
        return document


def delete_document(document):
    storage = get_storage()
    key, owner_id = document.storage_key, document.owner_id
    document.delete()  # hard delete (spec decision); history/tokens/jobs cascade
    storage.delete(key)
    invalidate_stats(owner_id)


def update_search_vector(document):
    """Postgres FTS vector; no-op elsewhere (SQLite uses the token fallback)."""
    if connection.vendor != "postgresql":
        return
    from django.contrib.postgres.search import SearchVector

    Document.objects.filter(id=document.id).update(
        search_vector=(SearchVector("title", weight="A", config="english")
                       + SearchVector("original_filename", weight="B", config="english")
                       + SearchVector("extracted_text", weight="C", config="english")))


def _maybe_webhook(document):
    if document.callback_url:
        from .tasks import deliver_webhook

        transaction.on_commit(lambda: deliver_webhook.delay(str(document.id)))


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
