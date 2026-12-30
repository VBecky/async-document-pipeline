from .base import *  # noqa: F403

DEBUG = True
CELERY_TASK_ALWAYS_EAGER = True  # local dev without Redis; set false to use a real worker
