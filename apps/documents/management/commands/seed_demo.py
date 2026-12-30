"""Seed a demo user + documents through the real pipeline (local storage).

Usage: python manage.py seed_demo   (password printed once; demo only)
"""
import hashlib

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.documents.services import complete_upload, create_upload_intent
from apps.documents.storage import get_storage

SAMPLES = [
    ("notes.txt", "text/plain",
     b"Async pipelines keep HTTP requests fast.\nWorkers extract text and metadata.\n"),
    ("readme.md", "text/markdown",
     b"# Ingestion\n\nUploads use signed URLs. Search uses full text ranking.\n"),
]


class Command(BaseCommand):
    help = "Create demo user and sample documents via the real upload pipeline."

    def handle(self, *args, **options):
        user, created = get_user_model().objects.get_or_create(
            username="demo", defaults={"email": "demo@example.com"})
        if created:
            user.set_password("demo-password-123")
            user.save()
            self.stdout.write("Created demo user (username=demo, password=demo-password-123)")
        for filename, content_type, data in SAMPLES:
            document, _ = create_upload_intent(
                user, title=filename, filename=filename, content_type=content_type,
                size=len(data), sha256=hashlib.sha256(data).hexdigest(),
                idempotency_key=f"seed-{filename}")
            if document.status == "PENDING_UPLOAD":
                get_storage().put_bytes(document.storage_key, data)
                with transaction.atomic():
                    complete_upload(document, actor="seed_demo")
                # on_commit dispatch needs a real commit; eager fallback:
                document.refresh_from_db()
                if document.status == "QUEUED":
                    from apps.documents.tasks import process_document

                    job = document.jobs.filter(status="PENDING").first()
                    if job:
                        process_document.delay(str(job.id))
            document.refresh_from_db()
            self.stdout.write(f"{filename}: {document.status} words={document.word_count}")
