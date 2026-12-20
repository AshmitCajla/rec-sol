"""Session recordings: candidate upload (consent-gated, idempotent, bounded), recruiter playback, isolation, erasure."""
import pytest
from app.config import get_settings
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")
WEBM = "video/webm;codecs=vp8,opus"


async def test_upload_and_play_back(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    ch = {"Authorization": f"Bearer {tok}", "Content-Type": WEBM}
    base = f"/api/candidates/{cid}/recordings/session/1700000000000"
    for seq, part in enumerate([b"AAAA", b"BBBB", b"CCCC"]):
        assert (await client.post(f"{base}/{seq}", content=part, headers=ch)).status_code == 200
    # A retried chunk is stored once.
    assert (await client.post(f"{base}/1", content=b"BBBB", headers=ch)).status_code == 200

    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert rec["kind"] == "session" and rec["chunks"] == 3 and rec["bytes"] == 12 and rec["complete"]
    r = await client.get(f"{base}", headers=hr)
    assert r.status_code == 200 and r.content == b"AAAABBBBCCCC" and r.headers["content-type"] == "video/webm"

    # Candidates cannot read recordings; other organisations cannot see them.
    assert (await client.get(f"/api/candidates/{cid}/recordings", headers={"Authorization": f"Bearer {tok}"})).status_code in (401, 403)
    other = await register(client)
    assert (await client.get(f"/api/candidates/{cid}/recordings", headers=other)).status_code == 404
    assert (await client.get(base, headers=other)).status_code == 404


async def test_upload_rules(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"], consent=False)
    ch = {"Authorization": f"Bearer {tok}", "Content-Type": WEBM}
    url = f"/api/candidates/{cid}/recordings/session/1/0"
    assert (await client.post(url, content=b"x", headers=ch)).status_code == 403  # no consent yet
    await client.post(f"/api/candidates/{cid}/consent", headers={"Authorization": f"Bearer {tok}"})
    assert (await client.post(url, content=b"x", headers={**ch, "Content-Type": "text/html"})).status_code == 415
    assert (await client.post(f"/api/candidates/{cid}/recordings/desktop/1/0", content=b"x", headers=ch)).status_code == 400
    big = b"x" * (get_settings().recording_max_chunk_bytes + 1)
    assert (await client.post(url, content=big, headers=ch)).status_code == 413
    assert (await client.post(url, content=b"x", headers=ch)).status_code == 200


async def test_gap_stops_playback_and_erasure_deletes(client):
    hr = await register(client)  # first user of an org is its admin
    iv = await create_interview(client, hr)
    cid, tok, _ = await invited_candidate(client, hr, iv["id"])
    ch = {"Authorization": f"Bearer {tok}", "Content-Type": WEBM}
    for seq in (0, 2):
        await client.post(f"/api/candidates/{cid}/recordings/screen/5/{seq}", content=f"P{seq}".encode(), headers=ch)
    [rec] = (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json()
    assert not rec["complete"]
    assert (await client.get(f"/api/candidates/{cid}/recordings/screen/5", headers=hr)).content == b"P0"

    r = await client.request("DELETE", f"/api/candidates/{cid}/personal-data", json={"reason": "candidate request"}, headers=hr)
    assert r.status_code == 200 and r.json()["removed"]["recording_chunks"] == 2
    assert (await client.get(f"/api/candidates/{cid}/recordings", headers=hr)).json() == []
