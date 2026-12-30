# Backend Concepts Matrix

Status key: **implemented+test** (executed test proves it) · **implemented**
(code/config present, real-service proof pending) · **designed** (documented
decision) · **N/A** (with reason).

| Concept | Status | Where / evidence |
|---|---|---|
| REST design + versioning | implemented+test | `/api/v1/`, resource endpoints, correct status codes (201/202/204/409/422) — docs/05, flow tests |
| JWT auth + refresh | implemented+test | SimpleJWT, rotation+blacklist, replay rejected — SEC-002/003 |
| RBAC/permissions + object-level isolation | implemented+test | Owner-only write, 404 isolation, staff read-all — SEC-005/006 |
| Validation + serializers | implemented+test | Intent serializer + service validation, password validators — UPL-001..003 |
| Pagination/filtering/search/ordering | implemented+test | PageNumber ≤100, status/type/date filters, ordering — SRCH-003/004 |
| OpenAPI/Swagger | implemented+test | drf-spectacular, 19 ops, 0 errors/warnings gate — NFR-003 |
| Structured errors | implemented+test | `{error:{code,message,details},request_id}` — NFR-001 |
| Request-ID + logging | implemented+test | Middleware propagates/generates ID, per-request + transition logs — NFR-001 |
| Throttling/rate-limiting | implemented+test | Scoped rates auth/intent/user/anon/signed-transfer/search; 429 enforced in test, not load-proven — SEC-007 |
| CORS + security headers | implemented | corsheaders allow-list, nosniff/frame/referrer, prod HSTS — SEC-008 |
| Caching + invalidation | implemented+test | Stats cached (locmem; Redis via env), invalidated on transitions; quota never reads the cache (fresh aggregate under owner lock, audit round) — DOC-011/012, SEC-013 |
| DB modelling/indexes/unique+check constraints | implemented+test | Partial-unique active job, idempotency unique, checks proven bypassing app — PIPE-004, NFR-009 |
| Transactions / select_for_update | implemented+test | Completion/retry/worker claim lock rows in atomic blocks; token redeem conditional UPDATE — services.py, tokens.py |
| N+1 optimisation (select_related) | implemented+test | List ≤4 queries for 5 docs asserted — SRCH-008 |
| Migrations | implemented+test | Initial migration, `--check` clean, conditional GIN step for Postgres |
| Celery async + retries/backoff + DLQ | implemented+test | Eager-proven retry→DEAD; real broker via compose — PIPE-010/017 |
| Celery beat scheduling | implemented+test | Expire intents, purge tokens, outbox re-dispatch tasks tested; schedule in config/celery.py — PIPE-014..016 |
| Outbox pattern | implemented+test | Job row in same tx as QUEUED, on_commit dispatch, beat safety net — PIPE-003/014 |
| Idempotency | implemented+test | Idempotency-Key on intent + DB constraint; idempotent worker task — UPL-006, PIPE-013 |
| Webhooks (HMAC, replay window, dedup) | implemented+test | Outbound signed completion webhook, timestamp header, SSRF guard + no redirects (audit round); inbound N/A (no external provider events) — PIPE-018, SEC-011 |
| State machines | implemented+test | Enforced transition table, illegal jumps rejected — PIPE-001/002 |
| Audit logging | implemented+test | StatusHistory per transition with actor/reason — PIPE-001 |
| File storage / presigned URLs | implemented+test | Local signed-token flow fully tested; S3 presign unit-tested with mocked boto3, live bucket pending — UPL-007..013 |
| Full-text search | implemented+test | Token fallback ranked+tested on SQLite; Postgres weighted FTS+GIN implemented, CI smoke provided — SRCH-001..006 |
| Health/readiness | implemented+test | `/health/live|ready` DB+storage checks — NFR-002 |
| Env config + secrets | implemented | Settings split, `.env.example`, no secrets in repo — NFR-004 |
| Docker/compose | implemented | web/worker/beat/Postgres/Redis/MinIO; Docker unavailable on build machine, not run — NFR-005 |
| CI | implemented | GitHub Actions: ruff/check/migrations/pytest + Postgres migrate/seed smoke; not pushed — NFR-006 |
| Admin | implemented | Documents/jobs/history/tokens registered — NFR-007 |
| Seed/demo management command | implemented+test | `seed_demo` through real pipeline, tested — NFR-008 |
| Observability notes | implemented | Request IDs, transition/failure logs, health, jobs/history endpoints — docs/08 |
| Backup/ops runbook | designed | DB+bucket joint backup, DLQ recovery, broker-outage behaviour — docs/08 |
