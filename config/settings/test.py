from .base import *  # noqa: F403

DEBUG = False
SECRET_KEY = "test-only-secret-key-at-least-32-chars-long"
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:",
                         "ATOMIC_REQUESTS": True}}
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = False
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
REST_FRAMEWORK = {**REST_FRAMEWORK, "DEFAULT_THROTTLE_RATES": {  # noqa: F405
    "user": "100000/day", "anon": "100000/day", "upload_intent": "100000/hour",
    "auth": "100000/hour", "signed_transfer": "100000/hour",
    "search": "100000/hour"}}
PIPELINE_RETRY_BASE_SECONDS = 0
LOGGING = {"version": 1, "disable_existing_loggers": False,
           "handlers": {"console": {"class": "logging.StreamHandler"}},
           "root": {"handlers": ["console"], "level": "WARNING"}}
