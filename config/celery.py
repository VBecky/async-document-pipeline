import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")
app = Celery("docpipe")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
app.conf.beat_schedule = {
    "expire-stale-pending-uploads": {
        "task": "apps.documents.tasks.expire_stale_pending_uploads",
        "schedule": crontab(minute=17),  # hourly
    },
    "purge-expired-tokens": {
        "task": "apps.documents.tasks.purge_expired_tokens",
        "schedule": crontab(hour=3, minute=23),  # daily
    },
    "dispatch-pending-outbox-jobs": {
        "task": "apps.documents.tasks.dispatch_pending_jobs",
        "schedule": 60.0,  # every minute: outbox safety net
    },
}
