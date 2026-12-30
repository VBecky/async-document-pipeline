# 05 — REST API Specification

Base `/api/v1/`, JWT Bearer auth unless noted. Errors:
`{"error": {"code", "message", "details"}, "request_id"}`.
Lists paginate (`count/next/previous/results`, `page_size` ≤ 100).

| Method & path | Auth | Behaviour |
|---|---|---|
| POST `auth/register/` | anon, throttled | Create user → 201 |
| POST `auth/login/` | anon, throttled | JWT access+refresh |
| POST `auth/refresh/` | refresh token | Rotated pair, old blacklisted |
| GET `auth/me/` | user | Current user |
| POST `documents/upload-intent/` | user, throttled | Body: filename, content_type, size, sha256, optional title/callback_url; header `Idempotency-Key`. → 201 {document, upload{method,url}, expires_in_seconds}; replay → 200 same document |
| PUT `documents/upload/{token}/` | signed token | Raw bytes, single-use → stored_bytes |
| POST `documents/{id}/complete/` | owner | Verify + queue → 202 (READY duplicate → 200, mismatch → 422 FAILED) |
| GET `documents/` | user | Own docs (staff: all); filters status/content_type/created_after/created_before, ordering |
| GET `documents/search/?q=` | user | Paginated search + `search.engine` naming ranked FTS vs fallback |
| GET `documents/stats/` | user | Usage vs quotas (cached) |
| GET `documents/{id}/` | owner/staff | Detail incl. extracted_text; others 404 |
| DELETE `documents/{id}/` | owner | Hard delete object+record → 204 |
| POST `documents/{id}/retry/` | owner | FAILED → QUEUED → 202; else 409 |
| GET `documents/{id}/history/` | owner/staff | Transition audit |
| GET `documents/{id}/jobs/` | owner/staff | Outbox/job attempts incl. dead-letter |
| GET `documents/{id}/download-url/` | owner/staff | READY only → expiring URL; else 409 |
| GET `documents/download/{token}/` | signed token | File bytes, single-use, nosniff |
| GET `/health/live/`, `/health/ready/` | anon | Liveness; readiness checks DB+storage |
| GET `/api/docs/`, `/api/schema/` | — | Swagger UI / OpenAPI |

Status codes: 400 validation/quota, 401 unauthenticated, 403 bad/expired/used
token or non-owner write, 404 not found / not yours, 409 invalid state,
413 too large, 422 completion verification failed, 429 throttled.
