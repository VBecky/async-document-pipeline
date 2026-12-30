# 08 — Deployment & Operations

## Local (no cloud)
`pip install -r requirements-dev.txt`, `python manage.py migrate`,
`python manage.py seed_demo`, `python manage.py runserver`
(dev settings: SQLite, local storage, eager Celery).

## Compose stack (provided, not run on the build machine — no Docker there)
`docker compose up --build` → web (gunicorn), worker, beat, Postgres 16,
Redis 7, MinIO (S3-compatible) with a `documents` bucket init job.
Set `STORAGE_BACKEND=s3` + `S3_*` to use presigned URLs against MinIO/S3.

## Environment
See `.env.example`: `DJANGO_SECRET_KEY`, `DATABASE_URL`, `CELERY_*`,
`STORAGE_BACKEND`/`S3_*`, quotas and TTLs, `WEBHOOK_SIGNING_SECRET`,
`REDIS_CACHE_URL` (cache falls back to local memory without it).

## Observability
Request-ID middleware + one log line per request; pipeline logs every
transition and failure with document id/attempt; `/health/live|ready`;
job/history endpoints expose attempts, dead-letter and audit per document.
Add Sentry/metrics at the platform layer in production (not bundled).

## Backup / runbook
- Back up Postgres (documents, jobs, history) and the object bucket together;
  a DB restore without objects leaves READY rows pointing at missing bytes
  (download then returns 410 — detectable, not silent).
- Dead-letter: inspect `GET documents/{id}/jobs/`, fix cause, `POST retry/`.
- Broker outage: outbox PENDING jobs re-dispatch via beat every minute once
  Redis returns; no document is lost.
- Key rotation: rotating `DJANGO_SECRET_KEY` invalidates outstanding signed
  tokens (≤15 min lifetime) — acceptable; schedule accordingly.
