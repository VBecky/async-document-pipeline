"""Metadata + text extraction with hard resource caps.

Pure functions over bytes: unit-testable without storage/Celery/DB.
Corrupt/oversized-content errors raise NonRetryableExtractionError so the
pipeline dead-letters immediately instead of burning retries on input that
can never succeed. Extracted text is truncated at a cap (flagged in
metadata) so a decompression-bomb PDF/text cannot blow up the database.
"""
import io
import re

from django.conf import settings

WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


class NonRetryableExtractionError(ValueError):
    pass


def tokenize(text: str):
    return WORD_RE.findall(text.lower())


def _cap_text(text, metadata):
    cap = settings.MAX_EXTRACTED_TEXT_CHARS
    metadata["extracted_chars"] = len(text)
    metadata["word_count"] = len(tokenize(text))  # full text, before truncation
    if len(text) > cap:
        metadata["extracted_text_truncated"] = True
        return text[:cap]
    metadata["extracted_text_truncated"] = False
    return text


def extract(content_type: str, data: bytes):
    metadata = {"size_bytes": len(data), "content_type": content_type}
    if content_type in {"text/plain", "text/markdown"}:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise NonRetryableExtractionError("text is not valid UTF-8") from exc
        if "\x00" in text:
            raise NonRetryableExtractionError("text contains NUL bytes")
        metadata["line_count"] = len(text.splitlines())
        return _cap_text(text, metadata), metadata
    if content_type == "application/pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError

        eof = data.rfind(b"%%EOF")
        if eof == -1 or data[eof + 5:].strip():
            raise NonRetryableExtractionError("PDF missing EOF or has trailing payload")
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise NonRetryableExtractionError("encrypted PDF not supported")
            if len(reader.pages) > settings.MAX_PDF_PAGES:
                raise NonRetryableExtractionError("PDF page count exceeds cap")
            pages = [(page.extract_text() or "") for page in reader.pages]
        except NonRetryableExtractionError:
            raise
        except (PyPdfError, ValueError, KeyError, IndexError) as exc:
            raise NonRetryableExtractionError(f"corrupt PDF ({exc.__class__.__name__})") from exc
        metadata["page_count"] = len(pages)
        return _cap_text("\n".join(pages), metadata), metadata
    if content_type in {"image/png", "image/jpeg"}:
        from PIL import Image, UnidentifiedImageError

        expected = "PNG" if content_type == "image/png" else "JPEG"
        # Polyglot guard: no payload appended after the image terminator.
        if expected == "PNG":
            iend = data.rfind(b"IEND")
            if iend == -1 or data[iend + 8:].strip(b"\x00\r\n\t "):
                raise NonRetryableExtractionError("PNG missing IEND or has trailing payload")
        elif data.rfind(b"\xff\xd9") < len(data.rstrip()) - 2:
            raise NonRetryableExtractionError("JPEG has trailing payload after EOI")
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format != expected:
                    raise NonRetryableExtractionError("image format does not match declared type")
                if image.width * image.height > settings.MAX_IMAGE_PIXELS:
                    raise NonRetryableExtractionError("image pixel count exceeds cap")
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                metadata.update({"width": image.width, "height": image.height,
                                 "format": image.format, "mode": image.mode})
        except NonRetryableExtractionError:
            raise
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise NonRetryableExtractionError(
                f"corrupt image ({exc.__class__.__name__})") from exc
        return "", metadata
    raise NonRetryableExtractionError(f"Unsupported content type for extraction: {content_type}")
