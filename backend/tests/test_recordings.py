"""Session recordings: consent-gated upload, private encrypted storage, signed short-lived playback with Range,
tenant isolation, deletion on consent withdrawal and erasure, and the strict 7-10 day media retention."""
import base64
import os
import uuid
from datetime import datetime, timedelta, timezone
import pytest
from pydantic import ValidationError
from sqlalchemy import select, update
from app.config import Settings, get_settings
from app.database import async_session
from app.models import AuditLog, Organization, RecordingSegment
from app.services import media_storage
from app.services.media_storage import LocalStorage
from app.services.privacy import purge_expired
from app.services.recordings import retention_days
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")
WEBM = "video/webm;codecs=vp8,opus"
HEAD = b"\x1a\x45\xdf\xa3"  # EBML magic: the first chunk of every WebM stream


@pytest.fixture
def storage(tmp_path, monkeypatch):
    s = LocalStorage(str(tmp_path / "media"))
    media_storage.set_storage(s)
    monkeypatch.setattr(get_settings(), "media_encryption_key", base64.b64encode(os.urandom(32)).decode())
    yield s
    media_storage.set_storage(None)


def _files(storage):
    return [p for p in storage.base.rglob("*") if p.is_file()] if storage.base.exists() else []


async def _upload(client, cid, tok, kind="session", segment=1700000000000, parts=(HEAD + b"AAAA", b"BBBB", b"CCCC")):
    ch = {"Authorization": f"Bearer {tok}", "Content-Type": WEBM}
    base = f"/api/candidates/{cid}/recordings/{kind}/{segment}"
    for seq, part in enumerate(parts):
        r = await client.post(f"{base}/{seq}", content=part, headers=ch)
        assert r.status_code == 200, r.text
    return base, ch


async def _play(client, hr, cid, seg_id, headers=None):
    r = await client.post(f"/api/candidates/{cid}/recordings/{seg_id}/playback", headers=hr)
    assert r.status_code == 200, r.text
    return await client.get(r.json()["url"], headers=headers or {})


async def test_upload_encrypted_and_play_back_with_signed_url(client, storage):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    base, ch = await _upload(client, cid, tok)
    # A retried chunk is stored once.
    r = await client.post(f"{base}/1", content=b"BBBB", headers=ch)
    assert r.status_code == 200 and r.json()["status"] == "duplicate"
    assert (await client.post(f"{base}/complete", json={"final_seq": 2}, headers={"Authorization": ch["Authorization"]})).json()["status"] == "complete"

    # At rest: every chunk is AES-GCM sealed; no plaintext media on disk.
    files = _files(storage)
    assert len(files) == 3 and all(f.read_bytes()[:4] == b"RSM1" and b"BBBB" not in f.read_bytes() for f in files)

    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert rec["kind"] == "session" and rec["chunks"] == 3 and rec["bytes"] == 16 and rec["complete"]
    assert rec["retention_days"] == 7
    expires = datetime.fromisoformat(rec["expires_at"])
    assert timedelta(days=6, hours=23) < expires - datetime.fromisoformat(rec["started_at"]) <= timedelta(days=7)

    r = await _play(client, hr, cid, rec["id"])
    assert r.status_code == 200 and r.content == HEAD + b"AAAABBBBCCCC" and r.headers["content-type"] == "video/webm"
    assert r.headers["cache-control"] == "private, no-store" and r.headers["accept-ranges"] == "bytes"
    # Range requests let the player seek (transcript click -> jump).
    r = await _play(client, hr, cid, rec["id"], headers={"Range": "bytes=6-9"})
    assert r.status_code == 206 and r.content == b"AABB" and r.headers["content-range"] == "bytes 6-9/16"

    # A playback event is audited.
    async with async_session() as db:
        assert (await db.execute(select(AuditLog).where(AuditLog.action == "recording_playback_issued"))).scalars().first()


async def test_recording_access_is_tenant_scoped_and_urls_are_signed(client, storage):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    await _upload(client, cid, tok)
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()

    # Candidates cannot list recordings; other organisations cannot list or sign them.
    assert (await client.get(f"/api/candidates/{cid}/recordings",
                             headers={"Authorization": f"Bearer {tok}"})).status_code in (401, 403)
    other = await register(client)
    assert (await client.get(f"/api/candidates/{cid}/recordings", headers=other)).status_code == 404
    assert (await client.post(f"/api/candidates/{cid}/recordings/{rec['id']}/playback", headers=other)).status_code == 404

    # A tampered or forged media token is refused; there is no unauthenticated path to media.
    url = (await client.post(f"/api/candidates/{cid}/recordings/{rec['id']}/playback", headers=hr)).json()["url"]
    assert (await client.get(url[:-3] + "abc")).status_code == 403
    assert (await client.get("/api/media/not-a-token")).status_code == 403
    # Expired links stop working.
    import jwt
    s = get_settings()
    stale = jwt.encode({"type": "media", "sub": rec["id"], "org": "x", "uid": "y",
                        "exp": datetime.now(timezone.utc) - timedelta(seconds=1)}, s.jwt_secret_key + ":media")
    assert (await client.get(f"/api/media/{stale}")).status_code == 403
    # A recruiter's (access) token is not a media token.
    assert (await client.get(f"/api/media/{hr['Authorization'].split()[1]}")).status_code == 403


async def test_upload_rules(client, storage):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"], consent=False)
    ch = {"Authorization": f"Bearer {tok}", "Content-Type": WEBM}
    url = f"/api/candidates/{cid}/recordings/session/1/0"
    assert (await client.post(url, content=HEAD + b"x", headers=ch)).status_code == 403  # no capture before consent
    await client.post(f"/api/candidates/{cid}/consent", headers={"Authorization": f"Bearer {tok}"})
    assert (await client.post(url, content=HEAD + b"x", headers={**ch, "Content-Type": "text/html"})).status_code == 415
    assert (await client.post(url, content=b"<html>not media", headers=ch)).status_code == 415  # magic bytes
    assert (await client.post(f"/api/candidates/{cid}/recordings/desktop/1/0", content=b"x", headers=ch)).status_code == 400
    big = b"x" * (get_settings().recording_max_chunk_bytes + 1)
    assert (await client.post(url, content=big, headers=ch)).status_code == 413

    async def chunked():  # no Content-Length: the per-chunk cap must still hold
        yield HEAD
        for _ in range(get_settings().recording_max_chunk_bytes // 65536 + 2):
            yield b"x" * 65536
    assert (await client.post(url, content=chunked(), headers=ch)).status_code == 413
    assert (await client.post(url, content=HEAD + b"x", headers=ch)).status_code == 200


async def test_gap_stops_playback_and_erasure_deletes_media(client, storage):
    hr = await register(client)  # first user of an org is its admin
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    ch = {"Authorization": f"Bearer {tok}", "Content-Type": WEBM}
    for seq, data in ((0, HEAD + b"P0"), (2, b"P2")):
        await client.post(f"/api/candidates/{cid}/recordings/screen/5/{seq}", content=data, headers=ch)
    assert (await client.post(f"/api/candidates/{cid}/recordings/screen/5/complete", json={"final_seq": 2},
                              headers={"Authorization": ch["Authorization"]})).json()["status"] == "partial"
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert not rec["complete"] and rec["status"] == "partial"
    assert (await _play(client, hr, cid, rec["id"])).content == HEAD + b"P0"

    r = await client.request("DELETE", f"/api/candidates/{cid}/personal-data", json={"reason": "candidate request"}, headers=hr)
    assert r.status_code == 200 and r.json()["removed"]["recording_chunks"] == 2
    assert _files(storage) == []
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert rec["status"] == "deleted" and rec["deletion_reason"] == "erasure"
    assert (await client.post(f"/api/candidates/{cid}/recordings/{rec['id']}/playback", headers=hr)).status_code == 404


async def test_seven_day_expiry_permanently_deletes_media(client, storage):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    await _upload(client, cid, tok)
    await _upload(client, cid, tok, kind="screen", segment=42)
    assert len(_files(storage)) == 6

    async with async_session() as db:  # day 6: nothing is deleted
        counts = await purge_expired(db, now=datetime.now(timezone.utc) + timedelta(days=6))
        await db.commit()
    assert counts.recording_segments == 0 and len(_files(storage)) == 6

    async with async_session() as db:  # day 7 + 1 minute: everything is gone, files and rows
        counts = await purge_expired(db, now=datetime.now(timezone.utc) + timedelta(days=7, minutes=1))
        await db.commit()
    assert counts.recording_segments == 2 and counts.recording_objects >= 6
    assert _files(storage) == []
    recs = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert {r["status"] for r in recs} == {"deleted"} and {r["deletion_reason"] for r in recs} == {"retention_expired"}
    async with async_session() as db:
        logs = (await db.execute(select(AuditLog).where(AuditLog.action == "recording_media_deleted"))).scalars().all()
    assert logs and logs[0].meta["reason"] == "retention_expired"


async def test_retention_is_capped_at_ten_days(client, storage, monkeypatch):
    with pytest.raises(ValidationError):
        Settings(recording_retention_days=11)
    with pytest.raises(ValidationError):
        Settings(recording_retention_days=0)
    assert Settings(recording_retention_days=10).recording_retention_days == 10

    org = Organization(name="x", slug="x", settings={"recording_retention_days": 30})
    assert retention_days(org) == 7  # an organisation can never extend beyond the deployment setting
    monkeypatch.setattr(get_settings(), "recording_retention_days", 10)
    assert retention_days(org) == 10
    org.settings = {"recording_retention_days": 3}
    assert retention_days(org) == 3

    # The admin setting: shorter is accepted, longer than the maximum is refused.
    hr = await register(client)
    assert (await client.patch("/api/org/settings", json={"recording_retention_days": 11}, headers=hr)).status_code == 422
    r = await client.patch("/api/org/settings", json={"recording_retention_days": 3}, headers=hr)
    assert r.status_code == 200 and r.json()["recording"]["retention_days"] == 3
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    await _upload(client, cid, tok)
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert rec["retention_days"] == 3


async def test_abandoned_and_orphaned_media_are_cleaned(client, storage):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    await _upload(client, cid, tok, parts=(HEAD + b"A",))  # the browser crashed: never finalised
    async with async_session() as db:
        await db.execute(update(RecordingSegment).values(last_chunk_at=datetime.now(timezone.utc) - timedelta(hours=2)))
        await db.commit()
    # A leftover file from a failed write, older than the maximum retention.
    stray = storage.base / "orphan" / "x.chunk.tmp"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"junk")
    old = (datetime.now() - timedelta(days=12)).timestamp()
    os.utime(stray, (old, old))
    async with async_session() as db:
        counts = await purge_expired(db)
        await db.commit()
    assert not stray.exists() and counts.recording_objects >= 1
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert rec["status"] == "partial"  # closed, still playable until it expires


async def test_withdrawing_consent_stops_uploads_and_deletes_media(client, storage):
    from app.services.ai_interviewer import interview_engine
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    c = uuid.UUID(cid)
    await interview_engine.start(c)
    base, ch = await _upload(client, cid, tok)
    assert _files(storage)
    r = await interview_engine.answer(c, "I don't want to be recorded anymore.", uuid.uuid4())
    assert r.terminated and r.termination_reason == "consent_withdrawn"
    assert _files(storage) == []
    assert (await client.post(f"{base}/3", content=b"DDDD", headers=ch)).status_code == 403
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert rec["status"] == "deleted" and rec["deletion_reason"] == "consent_withdrawn"


@pytest.mark.parametrize("policy", ["retain", "delete"])
async def test_final_flush_after_early_exit_follows_the_disclosed_policy(client, storage, monkeypatch, policy):
    from app.config import get_settings
    from app.services.ai_interviewer import interview_engine
    monkeypatch.setattr(get_settings(), "recording_on_withdrawal", policy)
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    await interview_engine.start(uuid.UUID(cid))
    base, ch = await _upload(client, cid, tok, parts=(HEAD + b"AAAA",))
    await interview_engine.withdraw(uuid.UUID(cid), "candidate_requested_exit")
    r = await client.post(f"{base}/1", content=b"LAST", headers=ch)
    done = await client.post(f"{base}/complete", json={"final_seq": 1}, headers={"Authorization": ch["Authorization"]})
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    if policy == "retain":
        assert r.status_code == 200 and done.json()["status"] == "complete" and rec["status"] == "complete"
    else:
        assert r.status_code == 409 and rec["status"] == "deleted" and not _files(storage)


def test_media_key_accepts_base64_or_generated_secret(monkeypatch):
    import base64, os
    import pytest as _pytest
    from app.config import get_settings
    from app.services import media_storage as m
    s = get_settings()
    raw = os.urandom(32)
    monkeypatch.setattr(s, "media_encryption_key", base64.b64encode(raw).decode())
    assert m._key_bytes() == raw
    monkeypatch.setattr(s, "media_encryption_key", "platform-generated-" + "q" * 30)  # e.g. Render generateValue
    k = m._key_bytes()
    assert len(k) == 32 and m._key_bytes() == k  # stable across calls
    monkeypatch.setattr(s, "media_encryption_key", "too-short")
    with _pytest.raises(m.MediaStorageError):
        m._key_bytes()


async def test_production_never_records_to_ephemeral_disk_silently(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "environment", "production")
    monkeypatch.setattr(s, "media_storage_backend", "local")
    monkeypatch.setattr(s, "media_ephemeral_ok", False)
    media_storage._HEALTH["status"] = None
    assert media_storage.recording_active() is False
    st = await media_storage.storage_status(force=True)
    assert st["state"] == "disabled" and not st["durable"] and not st["recording_active"]
    monkeypatch.setattr(s, "media_ephemeral_ok", True)  # explicit demo opt-in: on, but labelled as such
    st = await media_storage.storage_status(force=True)
    assert media_storage.recording_active() and st["state"] == "ephemeral" and "erased" in st["detail"]
    media_storage._HEALTH["status"] = None


async def test_replaced_media_key_stops_recording_and_fails_readiness(client, monkeypatch):
    from app.models import AppState
    s = get_settings()
    async with async_session() as db:
        await db.execute(AppState.__table__.delete())
        await db.commit()
        monkeypatch.setattr(s, "media_encryption_key", base64.b64encode(os.urandom(32)).decode())
        assert await media_storage.verify_media_key(db) == "recorded"
        assert await media_storage.verify_media_key(db) == "ok"
        monkeypatch.setattr(s, "media_encryption_key", base64.b64encode(os.urandom(32)).decode())  # someone replaced it
        assert await media_storage.verify_media_key(db) == "mismatch"
    try:
        assert media_storage.recording_active() is False
        media_storage._HEALTH["status"] = None
        r = await client.get("/api/ready")
        assert r.status_code == 503 and r.json()["media_storage"] == "key_mismatch"
    finally:
        media_storage._KEY_STATE["mismatch"] = False
        media_storage._HEALTH["status"] = None
        async with async_session() as db:
            await db.execute(AppState.__table__.delete())
            await db.commit()
