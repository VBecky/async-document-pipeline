# 04 — Database Design

## Tables
| Table | Purpose | Key fields |
|-------|---------|------------|
| `documents_document` | One uploaded file + processing state | UUID PK, owner FK, declared_* vs actual_*, status, storage_key (unique, opaque), extracted_text, metadata JSON, word_count, failure_reason, retry_count, duplicate_of self-FK, idempotency_key, callback_url, search_vector (tsvector) |
| `documents_processingjob` | Outbox + pipeline attempts / dead-letter | document FK, status PENDING/DISPATCHED/DONE/DEAD, attempts, last_error, available_at |
| `documents_statushistory` | Audit of every transition | from/to, reason, actor, timestamp |
| `documents_signedtoken` | Single-use token records | purpose upload/download, expires_at, used_at |

## Constraints & indexes (enforced in DB, not only in code)
- `storage_key` unique; declared_size > 0 and word_count ≥ 0 check constraints.
- Unique (owner, idempotency_key) where key non-empty — concurrent replay safe.
- Partial unique: at most one active (PENDING/DISPATCHED) job per document —
  double-completion cannot enqueue parallel pipelines.
- Indexes: (owner, status, -created_at), (owner, actual_sha256) for dedup,
  GIN on search_vector (Postgres-only migration step; SQLite skips it),
  (purpose, expires_at) for token purge.

## Concurrency
Completion, retry, expiry and worker claim all take `select_for_update` on
the document (and job) row inside `transaction.atomic`. Token redemption is
a conditional UPDATE (`used_at IS NULL`) so exactly one concurrent redeem wins.

## Search vector
Weighted: title A, filename B, extracted_text C, `english` config; updated by
the worker on Postgres only. SQLite keeps the column, uses token fallback.
