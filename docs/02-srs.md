# 02 — Software Requirements Specification (summary)

Full requirement IDs, priorities and acceptance criteria live in
`requirements-traceability-matrix.md`; this document states the behaviour.

## Actors
- **User** — registers, uploads, searches, downloads, deletes own documents.
- **Staff** — read-only visibility of all documents (support/moderation).
- **Worker** — Celery process running the extraction pipeline.
- **Receiver** — optional client webhook endpoint for completion events.

## Functional behaviour
1. Auth: register, JWT login (15 min access), rotating refresh with blacklist.
2. Upload intent validates filename/type/size/SHA-256 format, quotas and
   Idempotency-Key, then returns a presigned (S3) or signed-token (local)
   upload URL valid 15 minutes.
3. Upload PUT stores raw bytes directly to storage via that URL (single-use).
4. Completion verifies stored size, SHA-256 and magic bytes against the
   declaration; mismatch → FAILED with reason (422). Match → QUEUED + outbox
   job, or READY immediately if a same-owner duplicate already processed.
5. Worker extracts text (txt/md/PDF), image dimensions (png/jpg), metadata,
   word count; updates the FTS vector on Postgres; transitions to READY.
   Failures retry with exponential backoff (3 attempts) then dead-letter:
   job DEAD, document FAILED with reason. Manual retry re-queues FAILED docs.
6. Search: paginated, filters (status/type/date), ordering; ranked FTS on
   Postgres, token fallback elsewhere (engine named in the response).
7. Download only when READY, via expiring signed/presigned URL (5 minutes);
   raw storage keys are never exposed in any response.
8. Delete removes object + record. Stats endpoint reports usage vs quotas
   (cached, invalidated on every mutation).
9. Beat jobs expire stale PENDING_UPLOAD intents (24 h), purge expired
   tokens, and re-dispatch orphaned outbox jobs.

## Non-functional
Structured errors with request IDs; throttling (auth/intent/user/anon);
OpenAPI docs; health/readiness; env-only secrets; Docker/compose + CI;
no external calls in tests; honest environment labelling (SQLite vs Postgres).
