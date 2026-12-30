"""Extension / declared-type / magic-byte agreement checks.

The client declares filename, content type, size and SHA-256 at intent time;
completion re-derives the real type from the bytes. A mismatch is a hard
failure, never a silent correction — that is what stops a renamed executable
or a swapped payload from entering the pipeline.
"""

ALLOWED_TYPES = {
    ".pdf": {"application/pdf"},
    ".txt": {"text/plain"},
    ".md": {"text/markdown", "text/plain"},
    ".png": {"image/png"},
    ".jpg": {"image/jpeg"},
    ".jpeg": {"image/jpeg"},
}

CANONICAL_TYPE = {
    ".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
}


def extension_of(filename: str) -> str:
    name = (filename or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""


def declared_type_allowed(filename: str, content_type: str) -> bool:
    return content_type in ALLOWED_TYPES.get(extension_of(filename), set())


def sniff_content_type(filename: str, head: bytes):
    """Return the detected type, or None if bytes disagree with the extension."""
    ext = extension_of(filename)
    if ext == ".pdf":
        return "application/pdf" if head.startswith(b"%PDF-") else None
    if ext == ".png":
        return "image/png" if head.startswith(b"\x89PNG\r\n\x1a\n") else None
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg" if head.startswith(b"\xff\xd8\xff") else None
    if ext in {".txt", ".md"}:
        if b"\x00" in head:
            return None
        # Reject C0 controls (binary in disguise); allow tab/newline/CR/FF.
        if any(b < 0x20 and b not in (0x09, 0x0A, 0x0D, 0x0C) for b in head):
            return None
        # Incremental decode: a multi-byte char split at the head boundary
        # is not invalid UTF-8.
        import codecs
        try:
            codecs.getincrementaldecoder("utf-8")().decode(head, final=False)
        except UnicodeDecodeError:
            return None
        return CANONICAL_TYPE[ext]
    return None
