# 03 — Architecture

```mermaid
flowchart LR
    C[Client] -->|JWT| API[Django + DRF API]
    C -->|PUT bytes: presigned / signed-token URL| ST[(Storage<br/>S3/MinIO or local)]
    API -->|intent, completion verify| ST
    API -->|state + outbox job<br/>one transaction| DB[(PostgreSQL<br/>SQLite locally)]
    API -->|on_commit dispatch| Q[Redis broker]
    Q --> W[Celery worker<br/>extraction pipeline]
    W -->|read bytes| ST
    W -->|text, metadata, FTS vector| DB
    B[Celery beat] -->|expire intents, purge tokens,<br/>re-dispatch outbox| DB
    W -->|signed webhook| R[Client callback]
    C -->|search / download-url| API
```

## Components
- `apps/documents` — models, storage abstraction, signed tokens, sniffing,
  extraction, services (state machine/quotas/dedup), Celery tasks, views.
- `apps/common` — request-ID middleware/logging, structured errors,
  pagination, health/readiness.
- `config/settings/{base,dev,prod,test}` — env-driven; test = SQLite + eager Celery.

## Request-cycle rule
The API only validates declarations and stored-object facts (size/hash/type).
Extraction, tokenisation and indexing happen exclusively in the worker, so
upload latency is independent of document complexity.

## Failure handling
Worker failure → retry with backoff (10s·2ⁿ default) → dead-letter job +
FAILED document with reason + optional webhook. Lost dispatch → beat
re-dispatches PENDING outbox jobs; the task is idempotent, so double
delivery is harmless. Stale intents expire via beat.
