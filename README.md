# Async Document/Media Ingestion Pipeline API

A Django/DRF portfolio project by **Bekuma Biranu** (Python Backend Developer)
demonstrating how to keep HTTP request cycles fast while documents are
processed asynchronously: presigned-URL uploads, a worker extraction
pipeline, an enforced processing state machine, and full-text search.

## What it proves
- **Fast HTTP, heavy work in workers** — the API only validates declarations
  and stored-object facts; extraction/indexing happens in Celery tasks.
- **State machines** — `PENDING_UPLOAD → QUEUED → PROCESSING → READY/FAILED`,
  enforced in one service function, every transition audit-logged.
- **Verified uploads, not trusted uploads** — declared size/SHA-256/type are
  re-derived from stored bytes (magic-byte sniffing) before processing;
  mismatches fail terminally.
- **Reliable async** — transactional outbox + `on_commit` dispatch + beat
  re-dispatch, idempotent tasks, exponential-backoff retries, dead-letter
  state with reason, manual retry endpoint.
- **Real search** — weighted PostgreSQL FTS (`SearchVector`/`SearchRank`/GIN)
  in production, token fallback on SQLite, engine honestly named per response.
- **Security** — JWT with rotating blacklisted refresh, owner isolation (404),
  HMAC-signed single-use expiring upload/download tokens, quotas, throttling,
  signed completion webhooks. No storage paths ever exposed.

## Architecture
```mermaid
flowchart LR
    C[Client] -->|JWT| API[Django + DRF]
    C -->|PUT bytes via presigned/signed URL| ST[(S3/MinIO or local)]
    API -->|verify + outbox job, one transaction| DB[(PostgreSQL / SQLite)]
    API -->|on_commit| Q[Redis] --> W[Celery worker]
    W -->|extract text/metadata, FTS vector| DB
    W -->|signed webhook| C
```

## Quickstart (local, no cloud)
```bash
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo        # demo user + 2 processed docs
.venv/bin/python manage.py runserver        # dev: SQLite, local storage, eager Celery
.venv/bin/python -m pytest -q               # full suite
```
Swagger UI at `/api/docs/`, schema at `/api/schema/`, health at `/health/ready/`.

## Upload flow example
```bash
# 1. login, then declare the file (size + sha256 of the exact bytes)
curl -X POST localhost:8000/api/v1/documents/upload-intent/ \
  -H "Authorization: Bearer $ACCESS" -H "Idempotency-Key: my-upload-1" \
  -H "Content-Type: application/json" \
  -d '{"filename":"notes.txt","content_type":"text/plain","size":18,
       "sha256":"<sha256 of file>"}'
# 2. PUT raw bytes to the returned upload.url (presigned S3 or signed local URL)
curl -X PUT "$UPLOAD_URL" --data-binary @notes.txt
# 3. complete: server verifies size/hash/type, queues the worker
curl -X POST localhost:8000/api/v1/documents/$ID/complete/ -H "Authorization: Bearer $ACCESS"
# 4. poll GET /documents/$ID/ until READY, then /search/?q=... and /download-url/
```

## Stack
Django 5.2 · DRF · SimpleJWT · drf-spectacular · Celery + Redis ·
PostgreSQL (SQLite locally) · boto3 S3/MinIO · Pillow · pypdf · pytest · ruff.
Docker Compose stack (web/worker/beat/Postgres/Redis/MinIO) and GitHub
Actions CI included.

## Documentation
Spec-first, like a real build: `docs/01`–`08` (analysis, SRS, architecture,
DB design, API spec, testing, security, ops),
`docs/requirements-traceability-matrix.md` (88 requirements, honest statuses),
`docs/backend-concepts-matrix.md`.

## Honest limitations
- Tests run on SQLite + eager Celery + local storage. Postgres FTS ranking,
  Redis broker/cache, live S3/MinIO presigning, Docker and CI are implemented
  (compose + CI provided) but were **not run on the build machine** (no
  Docker/Redis/Postgres there) — the RTM marks them IMPLEMENTED, not VERIFIED.
- No OCR, virus scanning, chunked/resumable upload or soft delete (DESIGNED
  in the RTM with reasons). Callback URLs are SSRF-guarded (https + public
  IPs only, re-checked at delivery, redirects refused); residual
  DNS-rebinding TOCTOU is documented in docs/07.
- Max upload 25 MB by default (extraction reads bytes in the worker).
