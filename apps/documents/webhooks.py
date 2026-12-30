"""Outbound webhook target validation (SSRF guard).

A callback URL is user-controlled and the worker fetches it, so it is an
SSRF primitive unless restricted: https only, no credentials/fragment,
hostname must resolve exclusively to public addresses. Checked at intent
creation AND again at delivery (DNS can change between the two).
Redirects are refused at delivery so a public URL cannot bounce the
worker to a private one. Residual DNS-rebinding TOCTOU is documented in
docs/07-security.md.
"""
import ipaddress
import socket
from urllib.parse import urlparse

from django.conf import settings


class UnsafeCallbackUrl(ValueError):
    pass


def validate_callback_url(url):
    if not url:
        return url
    parsed = urlparse(url)
    allow_private = settings.WEBHOOK_ALLOW_PRIVATE_URLS
    if parsed.scheme != "https" and not (allow_private and parsed.scheme == "http"):
        raise UnsafeCallbackUrl("Callback URL must use https.")
    if parsed.username or parsed.password or parsed.fragment:
        raise UnsafeCallbackUrl("Callback URL must not contain credentials or a fragment.")
    host = parsed.hostname
    if not host:
        raise UnsafeCallbackUrl("Callback URL must have a host.")
    if allow_private:
        return url
    if host.lower() in {"localhost"} or host.lower().endswith(".local"):
        raise UnsafeCallbackUrl("Callback URL host is not public.")
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise UnsafeCallbackUrl("Callback URL host does not resolve.") from exc
    if not infos:
        raise UnsafeCallbackUrl("Callback URL host does not resolve.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise UnsafeCallbackUrl("Callback URL resolves to a non-public address.")
    return url
