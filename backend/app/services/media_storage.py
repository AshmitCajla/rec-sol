"""Private storage for recording media.

Backends:
  local  files under MEDIA_LOCAL_DIR (development, single host). Not served by any web server.
  s3     any S3-compatible bucket (AWS S3, Cloudflare R2, MinIO). Objects are written with server-side encryption;
         the bucket must block public access. Configure a lifecycle rule that expires objects under S3_PREFIX after
         10 days as a backstop for the application's own deletion (see documentation/PRIVACY.md).

Every chunk is additionally encrypted by the application with AES-256-GCM when MEDIA_ENCRYPTION_KEY is set
(required outside development/test for the local backend), so a copied disk or bucket does not expose media.
Nothing here ever produces a public URL: playback goes through short-lived signed API URLs (app/routers/recordings.py).
"""
import asyncio
import base64
import hashlib
import logging
import os
import time
from pathlib import Path
from app.config import get_settings

logger = logging.getLogger(__name__)

MAGIC_PLAIN = b"RSM0"
MAGIC_AESGCM = b"RSM1"


class MediaStorageError(Exception):
    pass


def _key_bytes() -> bytes | None:
    raw = get_settings().media_encryption_key
    if not raw:
        return None
    raw = raw.strip()
    try:
        norm = raw.replace("+", "-").replace("/", "_")
        key = base64.urlsafe_b64decode(norm + "=" * (-len(norm) % 4))
    except Exception:  # noqa: BLE001
        key = b""
    if len(key) == 32:
        return key
    # Any other high-entropy secret (for example a platform-generated value) is hashed into a 256-bit key.
    if len(raw) >= 32:
        return hashlib.sha256(raw.encode()).digest()
    raise MediaStorageError("MEDIA_ENCRYPTION_KEY must be base64 of 32 bytes, or a random secret of 32+ characters")


def seal(data: bytes, aad: bytes) -> bytes:
    key = _key_bytes()
    if key is None:
        return MAGIC_PLAIN + data
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = os.urandom(12)
    return MAGIC_AESGCM + nonce + AESGCM(key).encrypt(nonce, data, aad)


def open_sealed(blob: bytes, aad: bytes) -> bytes:
    if blob.startswith(MAGIC_PLAIN):
        return blob[4:]
    if blob.startswith(MAGIC_AESGCM):
        key = _key_bytes()
        if key is None:
            raise MediaStorageError("Media is encrypted but MEDIA_ENCRYPTION_KEY is not set")
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(key).decrypt(blob[4:16], blob[16:], aad)
    raise MediaStorageError("Unknown media format")


class LocalStorage:
    name = "local"

    def __init__(self, base: str):
        self.base = Path(base).resolve()

    def _path(self, key: str) -> Path:
        path = (self.base / key).resolve()
        if self.base not in path.parents:
            raise MediaStorageError("Invalid media key")
        return path

    def _put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.chmod(tmp, 0o600)
        tmp.replace(path)

    def _get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as e:
            raise MediaStorageError("Media object not found") from e

    def _delete_prefix(self, prefix: str) -> int:
        root = self._path(prefix.rstrip("/"))
        if not root.exists():
            return 0
        count = 0
        for p in sorted(root.rglob("*"), key=lambda x: len(x.parts), reverse=True):
            if p.is_file():
                p.unlink(missing_ok=True)
                count += 1
            else:
                try:
                    p.rmdir()
                except OSError:
                    pass
        try:
            root.rmdir()
        except OSError:
            pass
        return count

    def _sweep(self, older_than_seconds: float) -> int:
        """Delete any file (including .tmp leftovers of failed uploads) older than the cut-off."""
        if not self.base.exists():
            return 0
        cutoff, count = time.time() - older_than_seconds, 0
        for p in self.base.rglob("*"):
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                count += 1
        return count

    async def put(self, key, data):
        await asyncio.to_thread(self._put, key, data)

    async def get(self, key):
        return await asyncio.to_thread(self._get, key)

    async def delete_prefix(self, prefix):
        return await asyncio.to_thread(self._delete_prefix, prefix)

    async def sweep(self, older_than_seconds):
        return await asyncio.to_thread(self._sweep, older_than_seconds)


class S3Storage:
    name = "s3"

    def __init__(self):
        s = get_settings()
        import boto3  # imported lazily: only S3 deployments need it
        self.bucket = s.s3_bucket
        self.client = boto3.client(
            "s3", region_name=s.s3_region or None, endpoint_url=s.s3_endpoint_url or None,
            aws_access_key_id=s.s3_access_key_id or None, aws_secret_access_key=s.s3_secret_access_key or None)

    def _put(self, key, data):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ServerSideEncryption="AES256",
                               ContentType="application/octet-stream")

    def _get(self, key):
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as e:  # noqa: BLE001
            raise MediaStorageError("Media object not found") from e

    def _keys(self, prefix):
        token = None
        while True:
            kw = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kw["ContinuationToken"] = token
            page = self.client.list_objects_v2(**kw)
            yield from page.get("Contents", [])
            if not page.get("IsTruncated"):
                return
            token = page.get("NextContinuationToken")

    def _delete_keys(self, keys):
        count = 0
        for i in range(0, len(keys), 1000):
            batch = keys[i:i + 1000]
            self.client.delete_objects(Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True})
            count += len(batch)
        return count

    def _delete_prefix(self, prefix):
        return self._delete_keys([o["Key"] for o in self._keys(prefix)])

    def _sweep(self, older_than_seconds):
        cutoff = time.time() - older_than_seconds
        old = [o["Key"] for o in self._keys(get_settings().s3_prefix) if o["LastModified"].timestamp() < cutoff]
        return self._delete_keys(old)

    async def put(self, key, data):
        await asyncio.to_thread(self._put, key, data)

    async def get(self, key):
        return await asyncio.to_thread(self._get, key)

    async def delete_prefix(self, prefix):
        return await asyncio.to_thread(self._delete_prefix, prefix)

    async def sweep(self, older_than_seconds):
        return await asyncio.to_thread(self._sweep, older_than_seconds)


_storage = None


def get_storage():
    global _storage
    if _storage is None:
        s = get_settings()
        _storage = S3Storage() if s.media_storage_backend == "s3" else LocalStorage(s.media_local_dir)
    return _storage


def set_storage(storage) -> None:
    """Tests inject a storage backend."""
    global _storage
    _storage = storage


def chunk_key(org_id, candidate_id, kind: str, segment: int, seq: int) -> str:
    return f"{segment_prefix(org_id, candidate_id, kind, segment)}{seq:06d}.chunk"


def segment_prefix(org_id, candidate_id, kind: str, segment: int) -> str:
    return f"{candidate_prefix(org_id, candidate_id)}{kind}/{segment}/"


def candidate_prefix(org_id, candidate_id) -> str:
    return f"{get_settings().s3_prefix if get_settings().media_storage_backend == 's3' else ''}{org_id}/{candidate_id}/"
