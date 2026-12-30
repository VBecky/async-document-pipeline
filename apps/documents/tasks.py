import hashlib
import hmac
import json
import logging
import urllib.request

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .extraction import NonRetryableExtractionError, extract, tokenize
from .models import Document, DocumentStatus, JobStatus, ProcessingJob, SignedToken
from .services import InvalidTransition, _maybe_webhook, transition, update_search_vector
from .storage import get_storage
from .webhooks import UnsafeCallbackUrl, validate_callback_url

logger = logging.getLogger("docpipe.tasks")


@shared_task(bind=True, acks_late=True)
def process_document(self, job_id):
    """Idempotent pipeline task.

    Safe to deliver twice: a READY document / DONE job returns immediately,
    and the job+document rows are claimed with select_for_update.
    Failures retry with exponential backoff up to PIPELINE_MAX_ATTEMPTS,
    then the job lands in the dead-letter state (DEAD) and the document
    is FAILED with the reason — never silently dropped.
    """
    with transaction.atomic():
        try:
            job = (ProcessingJob.objects.select_for_update()
                   .select_related("document").get(id=job_id))
        except ProcessingJob.DoesNotExist:
            return {"status": "job_missing"}
        document = Document.objects.select_for_update().get(id=job.document_id)
        if document.status == DocumentStatus.READY or job.status == JobStatus.DONE:
            ProcessingJob.objects.filter(id=job_id).exclude(
                status=JobStatus.DONE).update(status=JobStatus.DONE)
            return {"status": "already_ready", "document_id": str(document.id)}
        if document.status not in {DocumentStatus.QUEUED, DocumentStatus.PROCESSING}:
            # Terminal for this job: never leave it PENDING for the beat
            # safety net to re-dispatch forever.
            ProcessingJob.objects.filter(id=job_id).update(status=JobStatus.DEAD)
            return {"status": f"skipped_{document.status.lower()}"}
        if (job.status == JobStatus.DISPATCHED
                and document.status == DocumentStatus.PROCESSING
                and job.updated_at > timezone.now() - timezone.timedelta(
                    seconds=settings.PIPELINE_CLAIM_TIMEOUT_SECONDS)):
            # Another delivery already claimed this job and is working.
            return {"status": "already_processing", "document_id": str(document.id)}
        job.status = JobStatus.DISPATCHED
        job.attempts += 1
        job.celery_task_id = self.request.id or job.celery_task_id
        job.save(update_fields=["status", "attempts", "celery_task_id", "updated_at"])
        if document.status == DocumentStatus.QUEUED:
            transition(document, DocumentStatus.PROCESSING, reason=f"attempt {job.attempts}")
        attempts = job.attempts

    try:
        data = get_storage().get_bytes(document.storage_key)
        text, metadata = extract(document.detected_content_type or document.declared_content_type,
                                 data)
        metadata["sha256"] = document.actual_sha256
        metadata["tokens_sample"] = tokenize(text)[:20]
        with transaction.atomic():
            document = Document.objects.select_for_update().get(id=document.id)
            if document.status == DocumentStatus.READY:
                return {"status": "already_ready", "document_id": str(document.id)}
            document.extracted_text = text
            document.metadata = metadata
            document.word_count = metadata.get("word_count", len(tokenize(text)))
            document.failure_reason = ""
            document.save(update_fields=["extracted_text", "metadata", "word_count",
                                         "failure_reason", "updated_at"])
            transition(document, DocumentStatus.READY, reason="extraction complete")
            ProcessingJob.objects.filter(id=job_id).update(
                status=JobStatus.DONE, last_error="")
            update_search_vector(document)
            _maybe_webhook(document)
        return {"status": "ready", "document_id": str(document.id)}
    except Document.DoesNotExist:
        return {"status": "document_deleted"}
    except Exception as exc:  # noqa: BLE001 - pipeline must record every failure mode
        logger.exception("pipeline failed document=%s attempt=%s", document.id, attempts)
        # User-visible reason is generic (no internal paths/messages);
        # detail stays in logs.
        safe_error = f"Processing failed ({exc.__class__.__name__})."
        non_retryable = isinstance(exc, NonRetryableExtractionError)
        try:
            with transaction.atomic():
                document = Document.objects.select_for_update().get(id=document.id)
                document.retry_count += 1
                document.save(update_fields=["retry_count", "updated_at"])
                if not non_retryable and attempts < settings.PIPELINE_MAX_ATTEMPTS:
                    try:
                        transition(document, DocumentStatus.QUEUED,
                                   reason=f"retry after failure: {exc.__class__.__name__}")
                    except InvalidTransition:
                        pass
                    backoff = settings.PIPELINE_RETRY_BASE_SECONDS * (2 ** (attempts - 1))
                    ProcessingJob.objects.filter(id=job_id).update(
                        status=JobStatus.PENDING, last_error=safe_error,
                        available_at=timezone.now() + timezone.timedelta(seconds=backoff))
                    transaction.on_commit(
                        lambda: process_document.apply_async(args=[str(job_id)], countdown=backoff))
                    return {"status": "retry_scheduled", "attempt": attempts}
                document.failure_reason = safe_error
                document.save(update_fields=["failure_reason", "updated_at"])
                try:
                    transition(document, DocumentStatus.FAILED, reason="max attempts exhausted")
                except InvalidTransition:
                    pass
                ProcessingJob.objects.filter(id=job_id).update(
                    status=JobStatus.DEAD, last_error=safe_error)
                _maybe_webhook(document)
            return {"status": "dead_letter", "attempt": attempts}
        except Document.DoesNotExist:
            return {"status": "document_deleted"}


@shared_task(bind=True, max_retries=3)
def deliver_webhook(self, document_id):
    """Signed completion webhook: HMAC-SHA256 over the JSON body, timestamp
    header for replay-window checks on the receiver side."""
    document = Document.objects.filter(id=document_id).first()
    if document is None:
        return {"status": "document_deleted"}
    if not document.callback_url:
        return {"status": "no_callback"}
    try:
        validate_callback_url(document.callback_url)
    except UnsafeCallbackUrl:
        logger.warning("webhook blocked unsafe callback document=%s", document_id)
        return {"status": "blocked_unsafe_callback"}
    payload = {"event": f"document.{document.status.lower()}",
               "document_id": str(document.id), "status": document.status,
               "word_count": document.word_count,
               "timestamp": int(timezone.now().timestamp())}
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    signature = hmac.new(settings.WEBHOOK_SIGNING_SECRET.encode(), body,
                         hashlib.sha256).hexdigest()
    request = urllib.request.Request(
        document.callback_url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "X-DocPipe-Signature": f"sha256={signature}",
                 "X-DocPipe-Timestamp": str(payload["timestamp"])})
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None  # a public URL must not bounce us to a private one

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=settings.WEBHOOK_TIMEOUT_SECONDS) as resp:
            return {"status": "delivered", "http_status": resp.status}
    except Exception as exc:  # noqa: BLE001
        raise self.retry(exc=exc, countdown=2 ** self.request.retries * 5) from exc


@shared_task
def expire_stale_pending_uploads():
    cutoff = timezone.now() - timezone.timedelta(hours=settings.PENDING_UPLOAD_EXPIRY_HOURS)
    stale = Document.objects.filter(status=DocumentStatus.PENDING_UPLOAD, created_at__lt=cutoff)
    count = 0
    for document in stale.iterator():
        try:
            with transaction.atomic():
                locked = Document.objects.select_for_update().get(id=document.id)
                if locked.status == DocumentStatus.PENDING_UPLOAD:
                    locked.failure_reason = "Upload intent expired before completion."
                    locked.save(update_fields=["failure_reason", "updated_at"])
                    transition(locked, DocumentStatus.FAILED, reason="pending upload expired",
                               actor="beat")
                    locked.tokens.filter(used_at__isnull=True).update(
                        used_at=timezone.now())
                    get_storage().delete(locked.storage_key)
                    count += 1
        except InvalidTransition:
            continue
    return {"expired": count}


@shared_task
def purge_expired_tokens():
    deleted, _ = SignedToken.objects.filter(expires_at__lt=timezone.now()).delete()
    return {"deleted": deleted}


@shared_task
def dispatch_pending_jobs():
    """Outbox safety net: re-dispatch PENDING jobs whose on_commit dispatch
    was lost (broker down, process killed). Idempotent task makes this safe."""
    from .services import dispatch_job

    ProcessingJob.objects.filter(status=JobStatus.PENDING).exclude(
        document__status__in=[DocumentStatus.QUEUED, DocumentStatus.PROCESSING]
    ).update(status=JobStatus.DEAD)
    due = (ProcessingJob.objects.filter(
        status=JobStatus.PENDING,
        document__status__in=[DocumentStatus.QUEUED, DocumentStatus.PROCESSING])
        .filter(available_at__isnull=True)
        | ProcessingJob.objects.filter(
            status=JobStatus.PENDING, available_at__lte=timezone.now(),
            document__status__in=[DocumentStatus.QUEUED, DocumentStatus.PROCESSING]))
    count = 0
    for job in due.distinct()[:100]:
        dispatch_job(job.id)
        count += 1
    return {"dispatched": count}
