# 01 — Analysis & Decisions

## Problem
Users upload documents/media; the API must stay fast while heavy work
(metadata/text extraction, indexing) happens asynchronously, with a visible,
trustworthy processing state and searchable results.

## Why this shape (what it proves)
- HTTP request cycle never does extraction work: intent → direct-to-storage
  upload → completion check → queue. Workers do the slow part.
- A strict state machine (`PENDING_UPLOAD → QUEUED → PROCESSING → READY/FAILED`)
  makes progress observable and illegal jumps impossible.
- Content is verified, not trusted: declared size/SHA-256/type are re-derived
  from stored bytes (magic-byte sniffing) before processing.

## Key decisions
| # | Decision | Rationale |
|---|----------|-----------|
| D1 | Presigned-URL upload flow; local signed-token endpoint as the no-cloud equivalent | Bytes never pass through Django in S3 mode; identical flow locally/in tests without AWS |
| D2 | Signed tokens are HMAC + DB record (single-use, revocable, expiring) | Stateless signatures alone cannot be single-use |
| D3 | Outbox job row + `transaction.on_commit` dispatch + beat re-dispatch | No lost jobs if broker/process dies between commit and dispatch |
| D4 | Completion mismatch (size/checksum/type) = terminal FAILED | Tampered/swapped payload must never enter the pipeline; user re-uploads via new intent |
| D5 | Dedup: same owner + same SHA-256 as a READY doc → link `duplicate_of`, copy extraction, no reprocessing | Saves worker cost; cross-user dedup rejected (privacy: would leak existence) |
| D6 | Hard delete (record + object, cascades history/jobs/tokens) | Simple, predictable; soft-delete/audit-retention is a product choice, noted as future work |
| D7 | Postgres FTS (weighted vector + GIN + rank) with SQLite token fallback | Real ranking in production; identical API contract locally; fallback honestly labelled in responses |
| D8 | Per-user quotas (count + storage bytes) enforced at intent | Stops abuse before bytes are stored |
| D9 | Owner isolation returns 404 for other users' documents; staff read-all, never write others' | Existence must not leak |
| D10 | Optional signed completion webhook (`callback_url`) | Clients learn READY/FAILED without polling; HMAC + timestamp for replay checks |
| D11 | Idempotency-Key on upload-intent | Safe client retries of intent creation |
| D12 | Max upload 25 MB default, types pdf/txt/md/png/jpg | Bounded worker memory (extraction reads bytes); explicit allow-list |

## Out of scope
OCR, virus scanning, transcoding, sharing/permissions beyond owner+staff,
versioning of a document, chunked/resumable uploads. Each is listed in the
RTM as DESIGNED or excluded with reason, not silently missing.
