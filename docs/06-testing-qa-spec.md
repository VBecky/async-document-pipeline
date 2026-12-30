# 06 — Testing & QA Specification

## Strategy
- pytest + pytest-django; Celery eager; SQLite in-memory; local storage in a
  temp dir; **no external calls** (S3/webhook transport mocked or unit-tested
  at the signing layer).
- Tests assert acceptance criteria from the RTM, not implementation trivia.
  VERIFIED in the RTM means an executed passing test asserts the criterion.
- Three recorded cycles: (1) full suite + gates, (2) added
  negative/security/edge/concurrency/query-count tests then rerun,
  (3) clean-room zip extract → fresh venv → migrate empty DB → suite + smoke.
- Coverage measured with pytest-cov; the real number is reported, no target
  theatre.

## Coverage areas
Intent validation & quotas & idempotency; token expiry/tamper/single-use/
wrong-purpose; checksum/size/magic mismatch; state-machine legal+illegal
transitions; pipeline READY (txt/md/pdf/png metadata+text), FAILED+retry+
dead-letter, idempotent redelivery; dedup; owner isolation (404) & staff
read-only; search find/rank-order/filters/pagination; signed download
expiry/single-use; delete removes object; webhook signing; beat tasks;
query-count bound on list; health; OpenAPI generation; ruff; migration check.

## Honest limits
SQLite results do not prove Postgres FTS ranking, GIN index use, Redis
broker behaviour or S3 presigning against a real bucket — those are
IMPLEMENTED/DESIGNED in the RTM until run against the real services
(compose file provided for that run).
