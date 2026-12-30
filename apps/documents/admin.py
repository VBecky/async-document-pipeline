from django.contrib import admin

from .models import Document, ProcessingJob, SignedToken, StatusHistory


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ["title", "owner", "status", "declared_content_type", "word_count",
                    "created_at"]
    list_filter = ["status", "declared_content_type"]
    search_fields = ["title", "original_filename"]
    readonly_fields = ["storage_key", "actual_sha256", "extracted_text", "metadata",
                       "created_at", "updated_at"]


@admin.register(ProcessingJob)
class ProcessingJobAdmin(admin.ModelAdmin):
    list_display = ["id", "document", "status", "attempts", "created_at"]
    list_filter = ["status"]


@admin.register(StatusHistory)
class StatusHistoryAdmin(admin.ModelAdmin):
    list_display = ["document", "from_status", "to_status", "actor", "created_at"]


@admin.register(SignedToken)
class SignedTokenAdmin(admin.ModelAdmin):
    list_display = ["id", "document", "purpose", "expires_at", "used_at"]
