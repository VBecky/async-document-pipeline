"""HMAC-signed, expiring, single-use tokens for local upload/download.

Token format: <token-record-uuid>.<expiry-unix>.<hmac-sha256-hex>
The signature covers id+purpose+document+expiry, so tampering with any part
fails verification; the DB record enforces single-use and revocation.
"""
import hashlib
import hmac
import time

from django.conf import settings
from django.utils import timezone

from .models import SignedToken


class TokenError(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def _sign(record: SignedToken) -> str:
    expiry = int(record.expires_at.timestamp())
    payload = f"{record.id}.{record.purpose}.{record.document_id}.{expiry}"
    return hmac.new(settings.SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()


def issue_token(document, purpose, ttl_seconds) -> str:
    # One live token per document+purpose: issuing a fresh URL revokes older
    # unused ones, so replayed intents cannot accumulate valid credentials.
    SignedToken.objects.filter(document=document, purpose=purpose,
                               used_at__isnull=True).update(used_at=timezone.now())
    record = SignedToken.objects.create(
        document=document, purpose=purpose,
        expires_at=timezone.now() + timezone.timedelta(seconds=ttl_seconds))
    return f"{record.id}.{int(record.expires_at.timestamp())}.{_sign(record)}"


def peek_token(raw: str, purpose: str) -> SignedToken:
    """Verify signature/expiry/unused WITHOUT consuming the token, so callers
    can validate request state first and a rejected request does not burn it."""
    parts = (raw or "").split(".")
    if len(parts) != 3:
        raise TokenError("invalid_token", "Malformed token.")
    token_id, expiry, signature = parts
    try:
        record = SignedToken.objects.select_related("document").get(id=token_id, purpose=purpose)
    except (SignedToken.DoesNotExist, ValueError) as exc:
        raise TokenError("invalid_token", "Unknown token.") from exc
    if not hmac.compare_digest(signature, _sign(record)):
        raise TokenError("invalid_token", "Bad token signature.")
    if int(expiry) != int(record.expires_at.timestamp()) or time.time() > int(expiry):
        raise TokenError("token_expired", "Token has expired.")
    if record.used_at is not None:
        raise TokenError("token_already_used", "Token has already been used.")
    return record


def redeem_token(raw: str, purpose: str) -> SignedToken:
    """Verify signature, expiry and single-use; mark used atomically."""
    record = peek_token(raw, purpose)
    # Single-use: conditional update wins exactly once even under concurrency.
    updated = SignedToken.objects.filter(id=record.id, used_at__isnull=True).update(
        used_at=timezone.now())
    if updated == 0:
        raise TokenError("token_already_used", "Token has already been used.")
    record.refresh_from_db()
    return record
