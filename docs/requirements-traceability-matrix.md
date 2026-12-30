# Requirements Traceability Matrix — Async Document Pipeline

Total **88** requirements: P0 52, P1 31, P2 5 (9 added in the independent audit round; SEC-011 promoted P2→P0).
Status counts: **VERIFIED 74**, **TESTED 0**, **IMPLEMENTED 9**, **DESIGNED 5** (sum 88).

VERIFIED = executed passing test asserts the acceptance criteria (SQLite + eager Celery + local storage unless stated).
IMPLEMENTED = code exists, not proven against the real service. DESIGNED = documented, not built.

| ID | Pri | Requirement | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|---|
| SEC-001 | P0 | Register with password validation | Weak password 400; valid 201 | test_register_login_me_and_refresh_rotation; test_weak_password_rejected_and_duplicate_username; test_duplicate_email_and_tampered_access_token | VERIFIED |
| SEC-002 | P0 | JWT login, 15-min access | Login returns access+refresh | test_register_login_me_and_refresh_rotation | VERIFIED |
| SEC-003 | P0 | Refresh rotation + blacklist | Replayed old refresh 401 | test_register_login_me_and_refresh_rotation | VERIFIED |
| SEC-004 | P0 | Unauthenticated access rejected | 401 on document list | test_unauthenticated_rejected | VERIFIED |
| SEC-005 | P0 | Owner isolation, existence not leaked | Other user detail/download-url/history 404, list empty | test_owner_isolation_404_and_staff_readonly; test_other_user_cannot_complete_or_retry_or_download_url | VERIFIED |
| SEC-006 | P1 | Staff read-all, never write others' | Staff GET 200, DELETE 403 | test_owner_isolation_404_and_staff_readonly | VERIFIED |
| SEC-007 | P1 | Throttling on auth/intent/user/anon/signed-transfer/search | Scoped rates configured; search scope returns 429 over limit | test_search_throttle_enforced; config/settings/base.py (not load-tested) | VERIFIED |
| SEC-008 | P1 | CORS allow-list + security headers | corsheaders + nosniff/frame/referrer; HSTS in prod settings | config/settings/base.py, prod.py | IMPLEMENTED |
| SEC-009 | P0 | Storage key never exposed | No storage_key/value in intent or detail responses | test_intent_response_never_exposes_storage_key; full-flow detail assert | VERIFIED |
| SEC-010 | P0 | Path traversal impossible | Traversal filename yields opaque key; storage containment raises | test_path_traversal_filename_cannot_escape_storage | VERIFIED |
| SEC-011 | P0 | Callback URL SSRF hardening | https-only, no credentials/fragment, host resolves only to public IPs at intent AND delivery, redirects refused | test_callback_url_ssrf_rejected_at_intent; test_callback_domain_resolving_to_private_ip_rejected; test_webhook_delivery_blocked_for_private_callback | VERIFIED |
| SEC-012 | P2 | Virus scanning / OCR | Uploaded files scanned; images OCR'd | docs/01 out of scope | DESIGNED |
| UPL-001 | P0 | Upload intent validates declared type vs extension | Mismatch/disallowed 400 | test_intent_rejects_disallowed_type; test_intent_rejects_extension_type_mismatch | VERIFIED |
| UPL-002 | P0 | Intent validates size bounds | 0 and >max 400 | test_intent_rejects_oversize_and_bad_checksum | VERIFIED |
| UPL-003 | P0 | Intent validates SHA-256 format | Non-hex/short 400 | test_intent_rejects_oversize_and_bad_checksum | VERIFIED |
| UPL-004 | P0 | Per-user document-count quota at intent | Over quota 400 | test_quota_document_count | VERIFIED |
| UPL-005 | P0 | Per-user storage quota at intent | Over quota 400 | test_quota_storage_bytes | VERIFIED |
| UPL-006 | P0 | Idempotency-Key replay returns original intent | Same id, 200, one row; DB unique constraint | test_idempotency_key_replay_returns_same_document; test_idempotency_unique_constraint_enforced_in_db | VERIFIED |
| UPL-007 | P0 | Local signed upload URL (HMAC, expiring) | PUT raw bytes stores object | full-flow tests via signed URL | VERIFIED |
| UPL-008 | P0 | Upload token single-use | Second PUT 403 | test_upload_token_single_use | VERIFIED |
| UPL-009 | P0 | Upload token tamper/garbage rejected | 403 | test_upload_token_tampered_and_garbage | VERIFIED |
| UPL-010 | P0 | Upload token expiry enforced | Expired 403 token_expired | test_upload_token_expired | VERIFIED |
| UPL-011 | P0 | Token purpose separation | Upload token cannot download 403 | test_wrong_purpose_token_rejected | VERIFIED |
| UPL-012 | P1 | S3 presigned PUT/GET generation | boto3 presign called with bucket/key/expiry (mocked) | test_s3_presigned_url_generation_unit | VERIFIED |
| UPL-013 | P1 | Live S3/MinIO upload against real bucket | Presigned PUT then completion READY | docker-compose provided; no Docker/S3 on build machine | IMPLEMENTED |
| UPL-014 | P2 | Chunked/resumable uploads | Interrupted large upload resumes | docs/01 out of scope | DESIGNED |
| DOC-001 | P0 | Completion verifies object exists | Missing object 422 object_missing, stays PENDING_UPLOAD | test_complete_without_upload_is_422 | VERIFIED |
| DOC-002 | P0 | Completion verifies size | Mismatch 422 + FAILED | test_size_mismatch_fails_document | VERIFIED |
| DOC-003 | P0 | Completion verifies SHA-256 | Mismatch 422 + FAILED with reason | test_checksum_mismatch_fails_document | VERIFIED |
| DOC-004 | P0 | Magic-byte sniffing vs declared type | Fake PDF 422 + FAILED; binary-as-text rejected | test_magic_byte_mismatch_rejected; test_binary_disguised_as_text_rejected_by_sniffing | VERIFIED |
| DOC-005 | P0 | Double completion rejected | Second complete 422 | test_double_complete_rejected | VERIFIED |
| DOC-006 | P0 | Same-owner duplicate linked, not reprocessed | READY, duplicate_of set, zero jobs, text copied | test_duplicate_same_owner_not_reprocessed | VERIFIED |
| DOC-007 | P0 | Cross-user duplicate not linked (no leak) | Processed independently, duplicate_of null | test_duplicate_across_users_not_linked | VERIFIED |
| DOC-008 | P1 | Document detail incl. extracted text/metadata | Fields present, no storage key | test_full_flow_ready_with_text_metadata_history | VERIFIED |
| DOC-009 | P0 | Hard delete removes record + object | 204, row gone, object gone, GET 404 | test_delete_removes_record_and_object | VERIFIED |
| DOC-010 | P2 | Soft delete with retention/audit | Deleted docs recoverable | Decision D6 hard delete | DESIGNED |
| DOC-011 | P1 | Stats endpoint usage vs quotas, cache invalidated | Counts update after upload | test_stats_and_cache_invalidation | VERIFIED |
| DOC-012 | P1 | Redis cache backend when configured | REDIS_CACHE_URL switches backend | config/settings/base.py; no Redis on build machine | IMPLEMENTED |
| PIPE-001 | P0 | State machine legal path with audit history | PENDING→QUEUED→PROCESSING→READY in history | test_full_flow_ready_with_text_metadata_history | VERIFIED |
| PIPE-002 | P0 | Illegal transitions rejected in service layer | InvalidTransition raised | test_state_machine_rejects_illegal_transitions | VERIFIED |
| PIPE-003 | P0 | Outbox job created with QUEUED, dispatched on commit | Job DONE attempts=1 after flow | test_full_flow_ready_with_text_metadata_history | VERIFIED |
| PIPE-004 | P0 | At most one active job per document (DB) | Second active job IntegrityError | test_one_active_job_constraint_enforced_in_db | VERIFIED |
| PIPE-005 | P0 | Text extraction txt with metadata/word count | Text, line_count, word_count correct | test_full_flow_ready_with_text_metadata_history | VERIFIED |
| PIPE-006 | P1 | Markdown extraction | READY, word_count ≥5 | test_markdown_extracted | VERIFIED |
| PIPE-007 | P0 | PDF extraction (pypdf) page count | page_count=2 READY | test_pdf_page_count_extracted | VERIFIED |
| PIPE-008 | P0 | Image metadata via Pillow (dimensions/format) | width/height/format correct | test_png_metadata_extracted | VERIFIED |
| PIPE-009 | P0 | Corrupt PDF fails, never silent READY | FAILED with reason | test_corrupt_pdf_fails_pipeline_not_silent_ready | VERIFIED |
| PIPE-010 | P0 | Retries with backoff then dead-letter | 3 attempts, job DEAD, FAILED, retry_count=3 | test_pipeline_failure_retries_then_dead_letters | VERIFIED |
| PIPE-011 | P0 | Manual retry of FAILED re-queues to READY | 202 then READY | test_manual_retry_after_failure | VERIFIED |
| PIPE-012 | P1 | Retry of non-FAILED rejected 409 | READY retry 409 | test_retry_non_failed_is_409 | VERIFIED |
| PIPE-013 | P0 | Task idempotent on redelivery | already_ready, state unchanged | test_task_idempotent_redelivery | VERIFIED |
| PIPE-014 | P1 | Outbox re-dispatch safety net (beat task) | PENDING job dispatched to READY | test_outbox_redispatch_safety_net | VERIFIED |
| PIPE-015 | P1 | Beat expires stale pending uploads | 48h intent FAILED via task | test_beat_expires_stale_pending_and_purges_tokens | VERIFIED |
| PIPE-016 | P1 | Beat purges expired tokens | Expired token rows deleted | test_beat_expires_stale_pending_and_purges_tokens | VERIFIED |
| PIPE-017 | P1 | Real Redis broker + worker + beat processes | Compose worker processes queued doc | docker-compose provided; no Docker/Redis on build machine | IMPLEMENTED |
| PIPE-018 | P0 | Signed completion webhook (HMAC + timestamp) | Signature verifies over body, event document.ready | test_webhook_signed_delivery | VERIFIED |
| PIPE-019 | P1 | Webhook no-callback no-op; delivery retries configured | no_callback; max_retries=3 in task | test_webhook_no_callback_is_noop | VERIFIED |
| PIPE-020 | P2 | Streaming extraction for very large files | No whole-file memory load | 25MB cap bounds memory (D12) | DESIGNED |
| SRCH-001 | P0 | Search finds matching, excludes non-matching | django query returns 2 of 3 | test_search_finds_and_excludes | VERIFIED |
| SRCH-002 | P1 | Title match ranks above body match (fallback score) | Zebra Handbook first | test_search_title_match_ranks_first | VERIFIED |
| SRCH-003 | P0 | Filters status/content-type/date + ordering | Counts and order correct; bad status 400 | test_search_filters_and_pagination; test_ordering_and_date_filters | VERIFIED |
| SRCH-004 | P0 | Pagination with page_size cap | count/next/results correct | test_search_filters_and_pagination | VERIFIED |
| SRCH-005 | P1 | Engine honestly named in response | token_fallback on SQLite | test_search_finds_and_excludes | VERIFIED |
| SRCH-006 | P1 | Postgres FTS weighted vector + SearchRank + GIN index | Ranked results on Postgres | search.py + conditional GIN migration; CI postgres step; not run locally (no Postgres) | IMPLEMENTED |
| SRCH-007 | P1 | Empty/no-match search behaviour | All docs / zero results, 200 | test_search_empty_query_and_no_match | VERIFIED |
| SRCH-008 | P1 | List query count bounded (no N+1) | ≤4 queries for 5 docs | test_list_query_count_bounded | VERIFIED |
| DL-001 | P0 | Signed download URL only when READY | PENDING 409; READY 200 + expiry | test_download_not_ready_409_and_expired_token; test_signed_download_flow_single_use | VERIFIED |
| DL-002 | P0 | Download token single-use, exact bytes | Bytes match; second GET 403 | test_signed_download_flow_single_use | VERIFIED |
| DL-003 | P0 | Expired download token rejected | 403 | test_download_not_ready_409_and_expired_token | VERIFIED |
| NFR-001 | P0 | Structured errors + request_id | error.code/message + request_id; header propagated | test_structured_error_shape; test_health_and_openapi_and_request_id | VERIFIED |
| NFR-002 | P1 | Health liveness/readiness (DB+storage) | 200 with checks ok | test_health_and_openapi_and_request_id | VERIFIED |
| NFR-003 | P1 | OpenAPI schema generation clean | 19 operations, 0 errors/warnings | spectacular gate (Cycle 1); schema content test | VERIFIED |
| NFR-004 | P1 | Settings split + env secrets | base/dev/prod/test; env-only secrets | config/settings/* | IMPLEMENTED |
| NFR-005 | P1 | Dockerfile + compose (web/worker/beat/pg/redis/minio) | Stack builds and runs | Files provided; Docker unavailable on build machine | IMPLEMENTED |
| NFR-006 | P1 | CI workflow (lint/check/migrations/tests/postgres smoke) | Green CI run | .github/workflows/ci.yml; not pushed/run | IMPLEMENTED |
| NFR-007 | P1 | Django admin for documents/jobs/history/tokens | Registered with list/search | apps/documents/admin.py | IMPLEMENTED |
| NFR-008 | P1 | Seed/demo command through real pipeline | 2 READY demo docs | test_seed_demo_command | VERIFIED |
| NFR-009 | P1 | DB check constraints (size>0 etc.) | IntegrityError bypassing app | test_check_constraints_enforced_in_db | VERIFIED |
| NFR-010 | P2 | Load/performance testing at scale | Measured throughput/latency | Not run; no invented numbers | DESIGNED |

| SEC-013 | P0 | Idempotency payload conflict + quota integrity | Same key/different payload 409; quota on fresh aggregates under owner-row lock, stale cache cannot bypass | test_idempotency_key_reuse_with_different_payload_is_409; test_quota_uses_fresh_counts_not_stale_cache | VERIFIED |
| UPL-015 | P0 | Signed upload size-capped + streamed | PUT > declared 413 without burning token; >2.5MB upload streams and processes | test_size_mismatch_fails_document; test_large_upload_over_2p5mb_streams_and_processes | VERIFIED |
| UPL-016 | P0 | No upload URL/token use after PENDING_UPLOAD | Replay after READY returns upload=null; token PUT on READY/FAILED 409, bytes unchanged | test_intent_replay_after_ready_gives_no_upload_url; test_expire_stale_upload_removes_object_and_revokes_token | VERIFIED |
| DOC-013 | P0 | Manual retry re-verifies object + retry cap | Checksum-failed doc retry 409 verification_failed, no job; cap 409 retry_exhausted | test_retry_cannot_bypass_checksum_verification; test_manual_retry_cap | VERIFIED |
| PIPE-021 | P0 | Extraction resource caps + polyglot/corrupt handling | Text truncated+flagged (word_count full), PDF page/EOF-trailing, PNG trailing, pixel cap, invalid UTF-8: FAILED once, no retry burn | test_extracted_text_capped_and_flagged; test_pdf_with_trailing_payload_dead_letters_without_retries; test_png_polyglot_trailing_payload_rejected; test_image_pixel_bomb_cap; test_pdf_page_cap; test_invalid_utf8_beyond_sniff_head_fails_once | VERIFIED |
| PIPE-022 | P1 | Worker claim/delete/dispatch races | Double dispatch already_processing; delete mid-processing no crash; terminal jobs cleaned, redelivery marks DONE; transition conditional update | test_double_dispatch_claim_does_not_double_process; test_delete_while_processing_does_not_crash_worker; test_dispatch_pending_cleans_terminal_jobs; test_redelivery_marks_pending_job_done; test_transition_conditional_update_loses_race_safely | VERIFIED |
| SRCH-009 | P1 | Search/filter abuse resistance | Bad date/content-type 400 not 500; query tokens capped; wildcards never leak other users/stats | test_search_bad_filters_are_400_not_500; test_search_wildcards_do_not_leak_other_users | VERIFIED |
| DL-004 | P0 | Download token lifecycle + header safety | Token dead after delete; not burned while not READY; filename header injection neutralised; new token revokes old | test_download_token_after_delete_is_dead; test_download_token_not_burned_while_not_ready; test_download_filename_header_injection_neutralised; test_new_token_revokes_previous_unused_token | VERIFIED |
| NFR-011 | P1 | No internal error/header leakage | failure_reason/last_error generic; X-Request-ID sanitised | test_pipeline_failure_retries_then_dead_letters; test_request_id_header_injection_replaced | VERIFIED |

## Honest gaps

- Postgres FTS ranking/GIN, Redis broker/cache, live S3/MinIO, Docker and CI are IMPLEMENTED, not VERIFIED: none of Docker/Redis/Postgres exist on the build machine. Compose + CI postgres smoke are provided to prove them.
- DESIGNED items (virus scan/OCR, chunked upload, soft delete, streaming extraction, load test) are deliberate scope decisions in docs/01, not hidden stubs. SSRF hardening was DESIGNED in the first build and implemented+verified in the audit round; residual DNS-rebinding TOCTOU between resolution check and connect is documented in docs/07.
- Audit round (independent, adversarial): 40 tests added (97 total, SQLite), coverage 90% over apps+config. First-build claims re-verified: 57 tests, ruff/check/migrations/OpenAPI clean; RTM evidence name typo fixed (SEC-001).
