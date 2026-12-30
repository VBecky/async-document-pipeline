<div align="center">

# Async Document/Media Ingestion Pipeline

**Fast HTTP request cycles, heavy document processing in background workers.**

[![CI](https://github.com/VBecky/async-document-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/VBecky/async-document-pipeline/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Django 5.2](https://img.shields.io/badge/Django-5.2-092E20?style=flat&logo=django&logoColor=white)](https://www.djangoproject.com/)
[![DRF](https://img.shields.io/badge/DRF-REST_API-A30000?style=flat)](https://www.django-rest-framework.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-FTS_+_CI-336791?style=flat&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![Celery](https://img.shields.io/badge/Celery-Redis-37814A?style=flat&logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Tests](https://img.shields.io/badge/tests-97_passing-success?style=flat)](#testing)
[![Coverage](https://img.shields.io/badge/coverage-90%25-success?style=flat)](#testing)

[Quickstart](#quickstart) · [Architecture](#architecture) · [API](#api-overview) · [Docs](#documentation) · [Portfolio](https://bekuma-biranu.vercel.app)

</div>

A Django/DRF backend demonstrating how to keep HTTP request cycles fast while documents are processed asynchronously: presigned-URL uploads, a worker extraction pipeline, an enforced processing state machine, and full-text search.

| Tests | Coverage | CI | Requirements |
| :---: | :---: | :---: | :---: |
| **97 passing** | **90%** | GitHub Actions · PostgreSQL service | **88** spec-first, traceability matrix |

## Highlights

| Area | What is implemented |
| --- | --- |
| **Fast HTTP, heavy work in workers** | The API only validates declarations and stored-object facts; extraction/indexing happens in Celery tasks |
| **State machine** | `PENDING_UPLOAD → QUEUED → PROCESSING → READY/FAILED`, enforced in one service function, every transition audit-logged |
| **Verified uploads** | Declared size/SHA-256/type are re-derived from stored bytes (magic-byte sniffing) before processing; mismatches fail terminally |
| **Reliable async** | Transactional outbox + `on_commit` dispatch + beat re-dispatch, idempotent tasks, exponential-backoff retries, dead-letter state with reason, manual retry endpoint |
| **Full-text search** | Weighted PostgreSQL FTS (`SearchVector`/`SearchRank`/GIN) with a token fallback for zero-setup local runs; the engine used is named in every response |
| **Security** | JWT with rotating blacklisted refresh, owner isolation (404), HMAC-signed single-use expiring upload/download tokens, quotas, throttling, signed completion webhooks, SSRF-guarded callbacks; no storage paths ever exposed |

## Architecture

```mermaid
flowchart LR
    C[Client] -->|JWT| API[Django + DRF]
    C -->|PUT bytes via presigned/signed URL| ST[(S3/MinIO or local storage)]
    API -->|verify + outbox job, one transaction| DB[(PostgreSQL)]
    API -->|on_commit| Q[Redis] --> W[Celery worker]
    W -->|extract text/metadata, FTS vector| DB
    W -->|signed webhook| C
```

**Stack:** Django 5.2 · DRF · SimpleJWT · drf-spectacular · Celery + Redis · PostgreSQL (CI-verified; SQLite for zero-setup local runs) · boto3 S3/MinIO · Pillow · pypdf · pytest · ruff

## Quickstart

Local run, no cloud account needed:

```bash
git clone https://github.com/VBecky/async-document-pipeline.git
cd async-document-pipeline
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo        # demo user + 2 processed docs
.venv/bin/python manage.py runserver
```

Swagger UI at `/api/docs/`, schema at `/api/schema/`, health at `/health/ready/`.
Docker Compose stack (web/worker/beat/Postgres/Redis/MinIO) included: `docker compose up --build`

### Upload flow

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

## API overview

Base path `/api/v1/` · full spec in [`docs/05-rest-api-spec.md`](docs/05-rest-api-spec.md)

| Method | Endpoint | Description |
| --- | --- | --- |
| `POST` | `/auth/register/` · `/auth/login/` · `/auth/refresh/` | Account + rotating JWT auth |
| `GET` | `/auth/me/` | Current user |
| `POST` | `/documents/upload-intent/` | Declare file (size + SHA-256), get upload URL; `Idempotency-Key` supported |
| `PUT` | `/documents/upload/{token}/` | Raw bytes via signed single-use token |
| `POST` | `/documents/{id}/complete/` | Verify size/hash/type, queue worker → `202` |
| `GET` | `/documents/` | Own documents (staff: all), filters + ordering |
| `GET` | `/documents/search/?q=` | Paginated full-text search |
| `GET` | `/documents/stats/` | Usage vs quotas (cached) |
| `GET` | `/documents/{id}/` | Detail incl. extracted text; others `404` |
| `DELETE` | `/documents/{id}/` | Hard delete object + record |
| `POST` | `/documents/{id}/retry/` | FAILED → QUEUED |
| `GET` | `/documents/{id}/history/` | State-transition audit |
| `GET` | `/documents/{id}/jobs/` | Outbox/job attempts incl. dead-letter |
| `GET` | `/documents/{id}/download-url/` | Expiring download URL (READY only) |
| `GET` | `/health/live/` · `/health/ready/` | Health checks |
| `GET` | `/api/docs/` · `/api/schema/` | Swagger UI + OpenAPI schema |

## Project structure

```text
apps/
  common/     shared errors, request-ids, health, throttling
  documents/  upload intents, verification, state machine, extraction, search
config/       settings (dev/prod), URLs, Celery app
docs/         spec-first package + traceability matrix
tests/        97 tests incl. adversarial audit round
```

## Testing

```bash
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
```

97 tests, 90% coverage. GitHub Actions CI runs the full suite against a PostgreSQL service; locally it runs zero-setup on SQLite with local storage.

## Documentation

| Document | Contents |
| --- | --- |
| [`docs/01-analysis-and-decisions.md`](docs/01-analysis-and-decisions.md) | Problem analysis + design decisions |
| [`docs/02-srs.md`](docs/02-srs.md) | Software requirements specification |
| [`docs/03-architecture.md`](docs/03-architecture.md) | Architecture + diagrams |
| [`docs/04-database-design.md`](docs/04-database-design.md) | Schema, constraints, indexes |
| [`docs/05-rest-api-spec.md`](docs/05-rest-api-spec.md) | Full REST API spec |
| [`docs/06-testing-qa-spec.md`](docs/06-testing-qa-spec.md) | Testing strategy |
| [`docs/07-security.md`](docs/07-security.md) | Security design (incl. SSRF guard) |
| [`docs/08-deployment-ops.md`](docs/08-deployment-ops.md) | Deployment + operations |
| [`docs/requirements-traceability-matrix.md`](docs/requirements-traceability-matrix.md) | 88 requirements → implementation + test evidence |
| [`docs/backend-concepts-matrix.md`](docs/backend-concepts-matrix.md) | Backend concepts coverage map |

## Scope & next steps

- Uploads up to 25 MB by default (configurable); extraction runs in the worker, never in the request cycle.
- Callback URLs are SSRF-guarded (https + public IPs only, re-checked at delivery, redirects refused) — see [`docs/07-security.md`](docs/07-security.md).
- Next steps: OCR for scanned documents, virus scanning on ingest, and chunked/resumable uploads for very large files.

---

<div align="center">

**Bekuma Biranu** — Python Backend Developer · Engineering Student at AASTU

[Portfolio](https://bekuma-biranu.vercel.app) · [LinkedIn](https://www.linkedin.com/in/bekuma-biranu/) · [GitHub](https://github.com/VBecky)

More backend systems: [Multi-Tenant Task API](https://github.com/VBecky/multi-tenant-task-api) · [Webhook Payment Ledger](https://github.com/VBecky/webhook-payment-ledger) · [E-commerce Order API](https://github.com/VBecky/ecommerce-order-api)

</div>
