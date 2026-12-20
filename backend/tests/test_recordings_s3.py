"""Recording lifecycle against a real S3-compatible server (MinIO, SeaweedFS, R2...).

Skipped unless TEST_S3_ENDPOINT, TEST_S3_BUCKET, TEST_S3_ACCESS_KEY and TEST_S3_SECRET_KEY are set, e.g.:
  docker run -d -p 127.0.0.1:9100:8333 chrislusf/seaweedfs server -s3   (see documentation/TESTING.md)
Checks what is actually in the bucket, not database rows: encrypted at rest, deleted on erasure and on expiry.
"""
import base64
import os
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import update
from app.config import get_settings
from app.database import async_session
from app.models import RecordingSegment
from app.services import media_storage
from app.services.media_storage import S3Storage, storage_status
from app.services.privacy import purge_expired
from tests.conftest import register, create_interview, invited_candidate
from tests.test_recordings import _upload, _play, HEAD

ENV = {k: os.environ.get(f"TEST_S3_{k}") for k in ("ENDPOINT", "BUCKET", "ACCESS_KEY", "SECRET_KEY")}
pytestmark = [pytest.mark.asyncio(loop_scope="session"),
              pytest.mark.skipif(not all(ENV.values()), reason="no S3-compatible test server configured")]


@pytest.fixture
def s3(monkeypatch):
    s = get_settings()
    for k, v in {"media_storage_backend": "s3", "s3_bucket": ENV["BUCKET"], "s3_endpoint_url": ENV["ENDPOINT"],
                 "s3_access_key_id": ENV["ACCESS_KEY"], "s3_secret_access_key": ENV["SECRET_KEY"],
                 "s3_region": "us-east-1", "s3_prefix": f"test-{os.urandom(4).hex()}/",
                 "s3_server_side_encryption": os.environ.get("TEST_S3_SSE", ""),
                 "media_encryption_key": base64.b64encode(os.urandom(32)).decode()}.items():
        monkeypatch.setattr(s, k, v)
    store = S3Storage()
    try:
        store.client.create_bucket(Bucket=ENV["BUCKET"])
    except Exception:  # noqa: BLE001 - already exists
        pass
    media_storage.set_storage(store)
    media_storage._HEALTH["status"] = None
    yield store
    store._delete_prefix(s.s3_prefix)
    media_storage.set_storage(None)
    media_storage._HEALTH["status"] = None


def _objects(store):
    return list(store._keys(get_settings().s3_prefix))


async def test_s3_upload_is_encrypted_playable_and_erased(client, s3):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    parts = (HEAD + b"SECRET-AUDIO-1", b"SECRET-AUDIO-2")
    await _upload(client, cid, tok, parts=parts)
    objs = _objects(s3)
    assert len(objs) == 2
    raw = s3._get(objs[0]["Key"])
    assert b"SECRET-AUDIO" not in raw and raw.startswith(b"RSM1")  # application-encrypted in the bucket
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    body = await _play(client, hr, cid, rec["id"])
    assert body.status_code == 200 and body.content == b"".join(parts)
    st = await storage_status(force=True)
    assert st["state"] == "durable" and st["reachable"] and st["durable"]
    r = await client.request("DELETE", f"/api/candidates/{cid}/personal-data", json={"reason": "test"}, headers=hr)
    assert r.status_code == 200, r.text
    assert _objects(s3) == []  # gone from the object store, not just the database


async def test_s3_retention_expiry_and_orphans_delete_objects(client, s3):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    await _upload(client, cid, tok)
    s3._put(f"{get_settings().s3_prefix}orphan/x.chunk", b"junk")  # a failed upload's leftover
    async with async_session() as db:
        await db.execute(update(RecordingSegment).where(RecordingSegment.candidate_id == cid)
                         .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        await db.commit()
        counts = await purge_expired(db)
        await db.commit()
    assert counts.recording_objects >= 3
    assert [o["Key"] for o in _objects(s3)] == [f"{get_settings().s3_prefix}orphan/x.chunk"]  # orphan is new
    assert s3._sweep(-60) == 1 and _objects(s3) == []  # the orphan sweep removes it once old enough
