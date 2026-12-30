import uuid

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from django.db.models import Q


class DocumentStatus(models.TextChoices):
    PENDING_UPLOAD = "PENDING_UPLOAD", "Pending upload"
    QUEUED = "QUEUED", "Queued"
    PROCESSING = "PROCESSING", "Processing"
    READY = "READY", "Ready"
    FAILED = "FAILED", "Failed"


# Enforced in the service layer (services.transition); kept here as the single source.
ALLOWED_TRANSITIONS = {
    DocumentStatus.PENDING_UPLOAD: {DocumentStatus.QUEUED, DocumentStatus.FAILED,
                                    DocumentStatus.READY},  # READY only via dedup shortcut
    DocumentStatus.QUEUED: {DocumentStatus.PROCESSING, DocumentStatus.FAILED},
    DocumentStatus.PROCESSING: {DocumentStatus.READY, DocumentStatus.FAILED,
                                DocumentStatus.QUEUED},  # QUEUED = retry requeue
    DocumentStatus.READY: set(),
    DocumentStatus.FAILED: {DocumentStatus.QUEUED},  # manual retry
}


class Document(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                              related_name="documents")
    title = models.CharField(max_length=255)
    original_filename = models.CharField(max_length=255)
    declared_content_type = models.CharField(max_length=100)
    declared_size = models.BigIntegerField()
    declared_sha256 = models.CharField(max_length=64)
    # Opaque server-generated key; never derived from the user filename, never exposed.
    storage_key = models.CharField(max_length=255, unique=True)
    status = models.CharField(max_length=20, choices=DocumentStatus.choices,
                              default=DocumentStatus.PENDING_UPLOAD, db_index=True)
    actual_size = models.BigIntegerField(null=True, blank=True)
    actual_sha256 = models.CharField(max_length=64, blank=True)
    detected_content_type = models.CharField(max_length=100, blank=True)
    extracted_text = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    word_count = models.IntegerField(default=0)
    failure_reason = models.TextField(blank=True)
    retry_count = models.IntegerField(default=0)
    duplicate_of = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="duplicates")
    idempotency_key = models.CharField(max_length=200, blank=True)
    callback_url = models.URLField(blank=True)
    search_vector = SearchVectorField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    ready_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["owner", "status", "-created_at"]),
            models.Index(fields=["owner", "actual_sha256"]),
            GinIndex(fields=["search_vector"], name="document_search_gin"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(declared_size__gt=0),
                                   name="document_declared_size_positive"),
            models.CheckConstraint(condition=Q(word_count__gte=0),
                                   name="document_word_count_nonnegative"),
            models.UniqueConstraint(
                fields=["owner", "idempotency_key"],
                condition=~Q(idempotency_key=""),
                name="document_owner_idempotency_unique"),
        ]

    def __str__(self):
        return f"{self.title} ({self.status})"


class JobStatus(models.TextChoices):
    PENDING = "PENDING", "Pending dispatch"
    DISPATCHED = "DISPATCHED", "Dispatched"
    DONE = "DONE", "Done"
    DEAD = "DEAD", "Dead letter"


class ProcessingJob(models.Model):
    """Outbox row: created in the same transaction as the QUEUED transition,
    dispatched via transaction.on_commit, re-dispatched by a beat safety net."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="jobs")
    status = models.CharField(max_length=20, choices=JobStatus.choices,
                              default=JobStatus.PENDING, db_index=True)
    attempts = models.IntegerField(default=0)
    last_error = models.TextField(blank=True)
    celery_task_id = models.CharField(max_length=255, blank=True)
    available_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            # At most one active job per document: double-completion / double-retry
            # cannot enqueue parallel pipelines.
            models.UniqueConstraint(
                fields=["document"],
                condition=Q(status__in=[JobStatus.PENDING, JobStatus.DISPATCHED]),
                name="one_active_job_per_document"),
        ]


class StatusHistory(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="history")
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20)
    reason = models.CharField(max_length=500, blank=True)
    actor = models.CharField(max_length=100, default="system")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]


class TokenPurpose(models.TextChoices):
    UPLOAD = "upload", "Upload"
    DOWNLOAD = "download", "Download"


class SignedToken(models.Model):
    """Server-side record behind an HMAC-signed token: makes tokens single-use
    and revocable, which a stateless signature alone cannot guarantee."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="tokens")
    purpose = models.CharField(max_length=20, choices=TokenPurpose.choices)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["purpose", "expires_at"])]
