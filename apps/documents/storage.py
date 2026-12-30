"""Storage abstraction.

Local backend: bytes live under MEDIA_ROOT; clients reach them only through
HMAC-signed, expiring, single-use token endpoints (tokens.py) — the local
equivalent of a presigned URL, so the full flow works with no cloud account.

S3 backend: real presigned PUT/GET URLs via boto3 (works with AWS S3 and
MinIO). Selected with STORAGE_BACKEND=s3; never required for tests.
"""
import hashlib
from pathlib import Path

from django.conf import settings


class ObjectNotFound(Exception):
    pass


class LocalStorage:
    backend = "local"

    def _path(self, key):
        root = Path(settings.MEDIA_ROOT).resolve()
        path = (root / key).resolve()
        if root != path and root not in path.parents:
            raise ValueError("storage key escapes media root")
        return path

    def put_bytes(self, key, data: bytes):
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get_bytes(self, key) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFound(key)
        return path.read_bytes()

    def get_head(self, key, n=8192) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFound(key)
        with path.open("rb") as fh:
            return fh.read(n)

    def put_stream(self, key, chunks, max_bytes) -> int:
        """Stream to disk with a hard cap; partial file removed on overflow."""
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        total = 0
        try:
            with path.open("wb") as fh:
                for chunk in chunks:
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError("upload exceeds declared size")
                    fh.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return total

    def open_stream(self, key):
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFound(key)
        return path.open("rb")

    def exists(self, key) -> bool:
        return self._path(key).is_file()

    def size(self, key) -> int:
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFound(key)
        return path.stat().st_size

    def sha256(self, key) -> str:
        digest = hashlib.sha256()
        with self._path(key).open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def delete(self, key):
        self._path(key).unlink(missing_ok=True)

    def presigned_upload_url(self, key, content_type, expires_in):
        return None  # local mode uses the signed-token endpoint instead

    def presigned_download_url(self, key, expires_in):
        return None

    def healthcheck(self) -> bool:
        root = Path(settings.MEDIA_ROOT)
        root.mkdir(parents=True, exist_ok=True)
        return root.is_dir()


class S3Storage:
    backend = "s3"

    def __init__(self):
        import boto3  # imported lazily: local mode never needs AWS config

        self.bucket = settings.S3_BUCKET
        self.client = boto3.client(
            "s3", endpoint_url=settings.S3_ENDPOINT_URL, region_name=settings.S3_REGION,
            aws_access_key_id=settings.S3_ACCESS_KEY_ID,
            aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY)

    def put_bytes(self, key, data: bytes):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)

    def get_bytes(self, key) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.client.exceptions.NoSuchKey as exc:
            raise ObjectNotFound(key) from exc

    def get_head(self, key, n=8192) -> bytes:
        try:
            body = self.client.get_object(
                Bucket=self.bucket, Key=key, Range=f"bytes=0-{n - 1}")["Body"]
            return body.read()
        except self.client.exceptions.NoSuchKey as exc:
            raise ObjectNotFound(key) from exc

    def put_stream(self, key, chunks, max_bytes) -> int:
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise ValueError("upload exceeds declared size")
        self.put_bytes(key, data)
        return len(data)

    def open_stream(self, key):
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        except self.client.exceptions.NoSuchKey as exc:
            raise ObjectNotFound(key) from exc

    def exists(self, key) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:  # noqa: BLE001 - head_object raises ClientError variants
            return False

    def size(self, key) -> int:
        try:
            return self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"]
        except Exception as exc:  # noqa: BLE001
            raise ObjectNotFound(key) from exc

    def sha256(self, key) -> str:
        digest = hashlib.sha256()
        try:
            body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        except self.client.exceptions.NoSuchKey as exc:
            raise ObjectNotFound(key) from exc
        for chunk in body.iter_chunks(1024 * 1024):
            digest.update(chunk)
        return digest.hexdigest()

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def presigned_upload_url(self, key, content_type, expires_in):
        return self.client.generate_presigned_url(
            "put_object",
            Params={"Bucket": self.bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=expires_in)

    def presigned_download_url(self, key, expires_in):
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=expires_in)

    def healthcheck(self) -> bool:
        self.client.head_bucket(Bucket=self.bucket)
        return True


def get_storage():
    if settings.STORAGE_BACKEND == "s3":
        return S3Storage()
    return LocalStorage()
