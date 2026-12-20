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
        sse = get_settings().s3_server_side_encryption
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType="application/octet-stream",
                               **({"ServerSideEncryption": sse} if sse else {}))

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


# ---------- Honest status: is recording on, and is the storage durable? ----------

_KEY_STATE = {"mismatch": False}
_HEALTH = {"at": 0.0, "status": None}
KEY_FP_STATE = "media_key_fingerprint"


def key_fingerprint() -> str | None:
    """A non-reversible identifier of the media key (not the key): detects a replaced key across deploys."""
    key = _key_bytes()
    return hashlib.sha256(b"rec-sol/media-key-check/v1" + key).hexdigest()[:16] if key else None


def is_durable() -> bool:
    return get_settings().media_storage_backend == "s3"


def recording_active() -> bool:
    """Recording happens only when the media can be kept as promised to the candidate.

    Outside development/test, local disk counts only when MEDIA_EPHEMERAL_OK is set (it is then labelled demo
    storage); a replaced encryption key stops new recordings until the mismatch is resolved.
    """
    s = get_settings()
    if not s.recording_enabled or _KEY_STATE["mismatch"]:
        return False
    if s.environment in ("development", "test"):
        return True
    return is_durable() or s.media_ephemeral_ok


async def verify_media_key(db) -> str:
    """Record the key fingerprint on first use; afterwards refuse to record with a different key.

    Returns "ok", "recorded" (first use), "no_key" or "mismatch". Never prints the key.
    """
    from sqlalchemy import select
    from app.models import AppState
    fp = key_fingerprint()
    if fp is None:
        return "no_key"
    row = (await db.execute(select(AppState).where(AppState.key == KEY_FP_STATE))).scalar_one_or_none()
    if row is None:
        db.add(AppState(key=KEY_FP_STATE, value=fp))
        await db.commit()
        _KEY_STATE["mismatch"] = False
        return "recorded"
    _KEY_STATE["mismatch"] = row.value != fp
    if _KEY_STATE["mismatch"]:
        logger.critical("MEDIA_ENCRYPTION_KEY differs from the key that encrypted existing recordings "
                        "(fingerprint %s, expected %s). Recording is OFF until the original key is restored.",
                        fp, row.value)
        return "mismatch"
    return "ok"


def _probe() -> str:
    storage = get_storage()
    if isinstance(storage, S3Storage):
        storage.client.head_bucket(Bucket=storage.bucket)
        return "ok"
    if isinstance(storage, LocalStorage):
        storage.base.mkdir(parents=True, exist_ok=True)
        return "ok" if os.access(storage.base, os.W_OK) else "not_writable"
    return "ok"  # injected test storage


async def storage_status(force: bool = False) -> dict:
    """What recruiters and operators are told about recording storage. Cached for 60 s (probes the bucket)."""
    s = get_settings()
    now = time.time()
    if not force and _HEALTH["status"] is not None and now - _HEALTH["at"] < 60:
        return _HEALTH["status"]
    backend = s.media_storage_backend
    try:
        reach = await asyncio.to_thread(_probe)
    except Exception as e:  # noqa: BLE001
        logger.warning("Media storage probe failed: %s", type(e).__name__)
        reach = f"error: {type(e).__name__}"
    if not s.recording_enabled:
        state, detail = "disabled", "Recording is turned off for this deployment."
    elif _KEY_STATE["mismatch"]:
        state, detail = "key_mismatch", ("The media encryption key changed. Existing recordings cannot be decrypted "
                                         "and new recording is off until the original key is restored.")
    elif reach != "ok":
        state, detail = "error", "Recording storage is unreachable; uploads will be retried by the browser."
    elif is_durable():
        state, detail = "durable", "Recordings are stored encrypted in private object storage."
    elif recording_active() and s.environment in ("development", "test"):
        state, detail = "local_dev", "Development storage on this machine's disk."
    elif recording_active():
        state, detail = "ephemeral", ("Demo storage: recordings are kept on the server's disk, which is erased on "
                                      "every redeploy. Configure S3/R2 storage before real hiring.")
    else:
        state, detail = "disabled", ("Recording is off: no durable storage is configured "
                                     "(set MEDIA_STORAGE_BACKEND=s3 with a private bucket).")
    out = {"backend": backend, "state": state, "durable": is_durable(), "recording_active": recording_active(),
           "reachable": reach == "ok", "encrypted": _key_bytes() is not None, "detail": detail,
           "retention_days": min(s.recording_retention_days, 10)}
    _HEALTH.update(at=now, status=out)
    return out
