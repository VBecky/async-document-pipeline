# 07 — Security

- **AuthN/Z**: JWT (15 min access, rotating+blacklisted refresh), owner
  isolation with 404 (no existence leak), staff read-all but no write on
  others' documents, throttling on auth, upload-intent, signed transfer and search.
- **Upload trust boundary**: declared type/size/SHA-256 validated at intent
  and re-derived from bytes at completion (magic bytes + hash + size).
  Allow-list pdf/txt/md/png/jpg; 25 MB cap; opaque server-generated storage
  keys (filename never becomes a path — traversal impossible by construction,
  and local storage re-checks containment).
- **Signed URLs**: HMAC-SHA256 over token id+purpose+document+expiry,
  constant-time compare, DB-backed single-use + expiry (15 min upload,
  5 min download). Raw storage paths/keys never appear in responses.
- **Download**: READY only, attachment disposition, `nosniff`.
- **Webhooks**: HMAC signature + timestamp header; secret from env.
  Callback URLs are SSRF-guarded (audit round): https only, no
  credentials/fragment, hostname must resolve exclusively to public
  addresses — checked at intent creation and again at delivery — and
  redirects are refused. Residual risk: DNS rebinding between the
  resolution check and the connect (TOCTOU) is not fully eliminated
  without pinning the resolved IP; `WEBHOOK_ALLOW_PRIVATE_URLS=true`
  disables the guard for local development only.
- **Platform**: env-only secrets, CORS allow-list, security headers
  (nosniff, frame deny, referrer policy; HSTS/secure cookies in prod
  settings), structured errors without stack traces, request IDs in logs.
- **Abuse**: per-user document/storage quotas at intent; stale intents expire.
- **Audit-round hardening**: retry re-verifies the stored object (no
  bypassing checksum failure), no upload URL is issued after
  PENDING_UPLOAD, signed PUT is streamed with the declared size as cap,
  quota checks use fresh aggregates under an owner-row lock (never the
  stats cache), idempotency-key payload conflicts are 409, extraction is
  resource-capped (text/pages/pixels, polyglot trailing-payload rejection,
  corrupt input dead-letters without burning retries), failure reasons
  shown to users are generic, and write endpoints return 404 (not 403)
  to non-staff strangers.
- **Known gaps (stated, not hidden)**: no virus scanning, no OCR.
