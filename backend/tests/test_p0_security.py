"""Phase 1 (P0) adversarial tests: candidate sessions, tenant isolation, abuse limits, privacy controls."""
import json
import uuid
from datetime import datetime, timedelta, timezone
import pytest
import websockets
import jwt
from sqlalchemy import text
from app.config import get_settings
from app.database import engine
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _forge(claims: dict, secret: str | None = None, alg: str = "HS256") -> str:
    s = get_settings()
    return jwt.encode(claims, secret or s.jwt_secret_key, algorithm=alg)


async def _sql(q: str, **params):
    async with engine.begin() as conn:
        return (await conn.execute(text(q), params))


async def _mark_evaluated(cid):
    await _sql("UPDATE candidates SET status = 'COMPLETED', completed_at = now(), stage = 'evaluated' WHERE id = :c", c=cid)


# ---------- candidate sessions ----------

async def test_expired_tampered_and_wrong_type_candidate_tokens_rejected(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv["id"])
    claims = jwt.decode(token, options={"verify_signature": False})
    path = f"/api/candidates/{cid}/conversation"

    expired = _forge({**claims, "exp": datetime.now(timezone.utc) - timedelta(seconds=5)})
    wrong_secret = _forge(claims, secret="not-the-server-secret-0123456789abcdef")
    as_access = _forge({**claims, "type": "access"})
    missing_scope = _forge({k: v for k, v in claims.items() if k not in ("iv", "ep")})
    unsigned = token.rsplit(".", 1)[0] + "."
    for bad in [expired, wrong_secret, as_access, missing_scope, unsigned, "x.y.z"]:
        r = await client.get(path, headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401, bad[:20]
    assert (await client.get(path, headers={"Authorization": f"Bearer {token}"})).status_code == 200


async def test_token_for_other_interview_rejected(client):
    hr = await register(client)
    iv1 = await create_interview(client, hr)
    iv2 = await create_interview(client, hr)
    cid, token, _ = await invited_candidate(client, hr, iv1["id"])
    claims = jwt.decode(token, options={"verify_signature": False})
    forged = _forge({**claims, "iv": iv2["id"]})  # signed correctly, wrong interview scope
    r = await client.get(f"/api/candidates/{cid}/conversation", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401


async def test_every_candidate_route_rejects_other_candidates_token(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid_a, token_a, _ = await invited_candidate(client, hr, iv["id"], name="A")
    cid_b, _, _ = await invited_candidate(client, hr, iv["id"], name="B", consent=False)
    h = {"Authorization": f"Bearer {token_a}"}
    for method, path, body in [("post", f"/api/candidates/{cid_b}/consent", None),
                               ("post", f"/api/candidates/{cid_b}/violations", {"type": "tab_hidden"}),
                               ("get", f"/api/candidates/{cid_b}/conversation", None)]:
        r = await client.request(method, path, json=body, headers=h)
        assert r.status_code == 403, path
    # Recruiter routes never accept a candidate token.
    for path in [f"/api/candidates/{cid_a}", f"/api/candidates/{cid_a}/transcript", f"/api/interviews/{iv['id']}"]:
        assert (await client.get(path, headers=h)).status_code == 401, path


async def test_regenerated_invite_revokes_old_link_and_sessions(client, live_server):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, old_token, old_invite = await invited_candidate(client, hr, iv["id"])
    h_old = {"Authorization": f"Bearer {old_token}"}

    ws = await websockets.connect(f"ws://{live_server}/ws/interview/{cid}")
    await ws.send(json.dumps({"type": "auth", "token": old_token}))
    assert json.loads(await ws.recv())["type"] == "connected"

    r = await client.post(f"/api/candidates/{cid}/invite", headers=hr)
    assert r.status_code == 200 and r.json()["expires_at"]
    new_invite = r.json()["invite_link"].rsplit("/", 1)[-1]

    # Live socket is closed on its next message; old token and old link no longer work.
    await ws.send(json.dumps({"type": "ping"}))
    with pytest.raises(websockets.ConnectionClosed) as exc:
        while True:
            last = json.loads(await ws.recv())
    assert last == {"type": "closing", "code": 4401, "reason": "Session revoked"}
    assert exc.value.rcvd.code == 4401
    assert (await client.get(f"/api/candidates/{cid}/conversation", headers=h_old)).status_code == 401
    assert (await client.post(f"/api/candidates/by-invite/{old_invite}/session")).status_code == 404
    async with websockets.connect(f"ws://{live_server}/ws/interview/{cid}") as ws2:
        await ws2.send(json.dumps({"type": "auth", "token": old_token}))
        assert json.loads(await ws2.recv()) == {"type": "closing", "code": 4401, "reason": "Session revoked"}
        with pytest.raises(websockets.ConnectionClosed) as exc:
            await ws2.recv()
        assert exc.value.rcvd.code == 4401

    # The new link works, and its session can connect.
    r = await client.post(f"/api/candidates/by-invite/{new_invite}/session")
    assert r.status_code == 200
    async with websockets.connect(f"ws://{live_server}/ws/interview/{cid}") as ws3:
        await ws3.send(json.dumps({"type": "auth", "token": r.json()["session_token"]}))
        assert json.loads(await ws3.recv())["type"] == "connected"


async def test_expired_invite_rejected(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    r = await client.post(f"/api/interviews/{iv['id']}/candidates/add", json={"name": "Late", "email": "l@x.io"}, headers=hr)
    assert r.json()["invite_expires_at"]
    invite = r.json()["invite_link"].rsplit("/", 1)[-1]
    await _sql("UPDATE candidates SET invite_expires_at = now() - interval '1 minute' WHERE id = :id",
               id=r.json()["candidate_id"])
    assert (await client.get(f"/api/candidates/by-invite/{invite}")).status_code == 410
    assert (await client.post(f"/api/candidates/by-invite/{invite}/session")).status_code == 410


# ---------- tenant isolation (two independent organisations) ----------

async def test_full_tenant_isolation_matrix(client):
    hr_a = await register(client, org="Org A")
    hr_b = await register(client, org="Org B")
    iv = await create_interview(client, hr_a)
    cid, _, _ = await invited_candidate(client, hr_a, iv["id"])
    await _sql("INSERT INTO evaluations (id, candidate_id, interview_id, version, overall_score, coverage) "
               "VALUES (:e, :c, :i, 1, 4.0, 1.0)", e=(ev := str(uuid.uuid4())), c=cid, i=iv["id"])
    await _mark_evaluated(cid)
    own = await client.post(f"/api/evaluations/{ev}/review", json={"decision": "hold", "feedback": "ok"}, headers=hr_a)
    assert own.status_code == 200

    reads = [f"/api/interviews/{iv['id']}", f"/api/interviews/{iv['id']}/candidates", f"/api/interviews/{iv['id']}/batches",
             f"/api/interviews/{iv['id']}/blueprint/validation", f"/api/interviews/{iv['id']}/evaluations",
             f"/api/interviews/{iv['id']}/comparison", f"/api/candidates/{cid}", f"/api/candidates/{cid}/transcript",
             f"/api/candidates/{cid}/violations", f"/api/candidates/{cid}/evaluation", f"/api/evaluations/{ev}/reviews"]
    for path in reads:
        r = await client.get(path, headers=hr_b)
        assert r.status_code == 404 or (r.status_code == 200 and r.json() == []), path
    writes = [("patch", f"/api/interviews/{iv['id']}", {"title": "x"}),
              ("post", f"/api/interviews/{iv['id']}/blueprint/approve", None),
              ("post", f"/api/interviews/{iv['id']}/regenerate-link", None),
              ("delete", f"/api/interviews/{iv['id']}", None),
              ("patch", f"/api/candidates/{cid}", {"name": "x"}),
              ("post", f"/api/candidates/{cid}/invite", None),
              ("post", f"/api/candidates/{cid}/evaluate", None),
              ("post", f"/api/evaluations/{ev}/review", {"decision": "reject", "feedback": "x"}),
              ("delete", f"/api/candidates/{cid}/personal-data", {"reason": "test"})]
    for method, path, body in writes:
        r = await client.request(method, path, json=body, headers=hr_b)
        assert r.status_code == 404, (method, path, r.status_code)
    # Org B's lists don't contain Org A's interview.
    assert all(i["id"] != iv["id"] for i in (await client.get("/api/interviews", headers=hr_b)).json())
    # Nothing Org B attempted changed Org A's data.
    assert (await client.get(f"/api/candidates/{cid}", headers=hr_a)).json()["name"] == "Asha Rao"
    assert len((await client.get(f"/api/evaluations/{ev}/reviews", headers=hr_a)).json()) == 1


# ---------- abuse limits ----------

async def test_forwarded_for_uses_proxy_appended_address(monkeypatch):
    from starlette.requests import Request
    from app.ratelimit import client_ip
    s = get_settings()
    monkeypatch.setattr(s, "trust_proxy_headers", True)
    monkeypatch.setattr(s, "trusted_proxy_hops", 1)

    def req(xff):
        return Request({"type": "http", "headers": [(b"x-forwarded-for", xff.encode())], "client": ("10.0.0.9", 1)})
    # A client can put anything on the left; only our proxy's appended entry counts.
    assert client_ip(req("1.2.3.4, 203.0.113.7")) == "203.0.113.7"
    assert client_ip(req("9.9.9.9, 8.8.8.8, 203.0.113.7")) == "203.0.113.7"
    monkeypatch.setattr(s, "trust_proxy_headers", False)
    assert client_ip(req("1.2.3.4")) == "10.0.0.9"


async def test_login_limited_per_account_across_ips(client, monkeypatch):
    from app import ratelimit
    await register(client, email="victim@example.com")
    ips = iter(f"198.51.100.{i}" for i in range(1, 100))
    monkeypatch.setattr(ratelimit, "client_ip", lambda request: next(ips))  # every attempt from a new IP
    codes = [(await client.post("/api/auth/login", json={"email": "victim@example.com", "password": "nope-nope"})).status_code
             for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]
    # Even the right password is refused while the account is locked, so guessing gains nothing.
    r = await client.post("/api/auth/login", json={"email": "victim@example.com", "password": "password123"})
    assert r.status_code == 429


async def test_metrics_requires_token(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "metrics_token", "metrics-secret-for-test")
    assert (await client.get("/api/metrics")).status_code == 401
    assert (await client.get("/api/metrics", headers={"Authorization": "Bearer wrong"})).status_code == 401
    r = await client.get("/api/metrics", headers={"Authorization": "Bearer metrics-secret-for-test"})
    assert r.status_code == 200 and "connected_sessions" in r.json()
    monkeypatch.setattr(s, "metrics_token", "")
    monkeypatch.setattr(s, "environment", "production")
    assert (await client.get("/api/metrics")).status_code == 404


# ---------- decisions and comparison integrity ----------

async def test_review_decisions_and_override_audit(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    ev = str(uuid.uuid4())
    await _sql("INSERT INTO evaluations (id, candidate_id, interview_id, version, overall_score, coverage, "
               "overall_recommendation) VALUES (:e, :c, :i, 1, 2.0, 1.0, 'REJECT')", e=ev, c=cid, i=iv["id"])
    await _mark_evaluated(cid)
    url = f"/api/evaluations/{ev}/review"
    assert (await client.post(url, json={"decision": "advance"}, headers=hr)).status_code == 422  # reason required
    assert (await client.post(url, json={"decision": "advance", "feedback": ""}, headers=hr)).status_code == 422
    assert (await client.post(url, json={"decision": "hire-now", "feedback": "x"}, headers=hr)).status_code == 422
    r = await client.post(url, json={"decision": "reinterview", "override_recommendation": "advance",
                                     "feedback": "Network dropped during system design"}, headers=hr)
    assert r.status_code == 200 and r.json()["decision"] == "reinterview"
    row = (await _sql("SELECT metadata FROM audit_logs WHERE action = 'recruiter_review_added'")).scalar_one()
    assert row["override"] == "advance" and row["ai_recommendation"] == "reject" and row["decision"] == "reinterview"


async def test_comparison_flags_mixed_rubric_versions(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    current = (await client.get(f"/api/interviews/{iv['id']}", headers=hr)).json()["rubric_version"]
    c1, _, _ = await invited_candidate(client, hr, iv["id"], name="Zed")
    c2, _, _ = await invited_candidate(client, hr, iv["id"], name="Amy")
    for cid, version, score in [(c1, current, 4.5), (c2, "old-version", 3.0)]:
        await _sql("INSERT INTO evaluations (id, candidate_id, interview_id, version, overall_score, coverage, "
                   "rubric_version) VALUES (:e, :c, :i, 1, :s, 1.0, :v)",
                   e=str(uuid.uuid4()), c=cid, i=iv["id"], s=score, v=version)
    body = (await client.get(f"/api/interviews/{iv['id']}/comparison", headers=hr)).json()
    assert [w["code"] for w in body["warnings"]] == ["mixed_rubric_versions"]
    assert [r["name"] for r in body["candidates"]] == ["Amy", "Zed"]  # alphabetical, not a ranking
    assert {r["name"]: r["current_rubric"] for r in body["candidates"]} == {"Amy": False, "Zed": True}


# ---------- privacy ----------

async def _completed_candidate_with_data(client, hr, iv_id, name="Asha Rao"):
    cid, token, invite = await invited_candidate(client, hr, iv_id, name=name)
    h = {"Authorization": f"Bearer {token}"}
    await client.post(f"/api/candidates/{cid}/violations", json={"type": "tab_hidden"}, headers=h)
    conv = (await _sql("SELECT id FROM conversations WHERE candidate_id = :c", c=cid)).scalar_one()
    await _sql("INSERT INTO messages (id, conversation_id, role, content, turn_id, sequence_number) "
               "VALUES (gen_random_uuid(), :v, 'CANDIDATE', 'my secret project at Initech', gen_random_uuid(), 1)", v=conv)
    ev = str(uuid.uuid4())
    await _sql("INSERT INTO evaluations (id, candidate_id, interview_id, version, overall_score, coverage, summary) "
               "VALUES (:e, :c, :i, 1, 4.0, 1.0, 'Asha described Initech')", e=ev, c=cid, i=iv_id)
    await _sql("INSERT INTO evaluation_evidence (id, evaluation_id, competency, weight, score, status, evidence_quotes, "
               "explanation, confidence) VALUES (gen_random_uuid(), :e, 'APIs', 1.0, 4, 'assessed', "
               "'[\"my secret project at Initech\"]', 'quoted Initech', 'HIGH')", e=ev)
    await _sql("UPDATE candidates SET resume_text = 'Asha Rao, asha@x.io, +91 99999', status = 'COMPLETED', "
               "completed_at = now() - interval '400 days', created_at = now() - interval '400 days', stage = 'evaluated' "
               "WHERE id = :c", c=cid)
    await client.post(f"/api/evaluations/{ev}/review", json={"decision": "advance", "feedback": "Asha was great"}, headers=hr)
    return cid, token, invite, ev


async def test_candidate_erasure_removes_pii_and_revokes_access(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, token, invite, ev = await _completed_candidate_with_data(client, hr, iv["id"])

    url = f"/api/candidates/{cid}/personal-data"
    assert (await client.request("delete", url, json={}, headers=hr)).status_code == 422  # reason required
    r = await client.request("delete", url, json={"reason": "Candidate requested deletion"}, headers=hr)
    assert r.status_code == 200 and r.json()["removed"]["messages"] == 1

    cand = (await client.get(f"/api/candidates/{cid}", headers=hr)).json()
    assert cand["name"] == "Erased candidate" and cand["email"] is None and cand["erased_at"]
    assert (await client.get(f"/api/candidates/{cid}/transcript", headers=hr)).json() == []
    assert (await client.get(f"/api/candidates/{cid}/violations", headers=hr)).json() == []
    evaluation = (await client.get(f"/api/candidates/{cid}/evaluation", headers=hr)).json()
    assert evaluation["overall_score"] == 4.0  # non-identifying hiring record kept
    assert all(e["evidence_quotes"] == [] and e["explanation"] is None for e in evaluation["evidence"])
    review = (await client.get(f"/api/evaluations/{ev}/reviews", headers=hr)).json()[0]
    assert review["decision"] == "advance" and review["feedback"] == "[erased]"
    dump = json.dumps([list(r) for r in (await _sql("SELECT * FROM candidates WHERE id = :c", c=cid)).all()], default=str)
    assert "asha" not in dump.lower() and "initech" not in dump.lower()
    audit_dump = json.dumps([r[0] for r in (await _sql("SELECT metadata FROM audit_logs")).all()])
    assert "initech" not in audit_dump.lower()

    # Access is gone and the record can't be repopulated.
    assert (await client.get(f"/api/candidates/{cid}/conversation",
                             headers={"Authorization": f"Bearer {token}"})).status_code == 401
    assert (await client.post(f"/api/candidates/by-invite/{invite}/session")).status_code == 404
    assert (await client.patch(f"/api/candidates/{cid}", json={"name": "Back"}, headers=hr)).status_code == 400
    again = await client.request("delete", url, json={"reason": "again"}, headers=hr)
    assert again.json()["status"] == "already_erased"


async def test_erasure_requires_admin(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    cid, _, _ = await invited_candidate(client, hr, iv["id"])
    await _sql("UPDATE users SET role = 'RECRUITER'")
    r = await client.request("delete", f"/api/candidates/{cid}/personal-data", json={"reason": "x" * 5}, headers=hr)
    assert r.status_code == 403


async def test_retention_purges_only_expired_records(client, monkeypatch):
    from app.database import async_session
    from app.services.privacy import purge_expired
    hr = await register(client)
    iv = await create_interview(client, hr)
    old, _, _, _ = await _completed_candidate_with_data(client, hr, iv["id"], name="Old")
    fresh, _, _ = await invited_candidate(client, hr, iv["id"], name="Fresh")
    await _sql("UPDATE candidates SET resume_text = 'fresh resume' WHERE id = :c", c=fresh)
    await _sql("""UPDATE candidates SET resume_profile = '{"fields": {"name": {"value": "x"}}}'""")
    await _sql("UPDATE proctoring_violations SET timestamp = now() - interval '100 days' WHERE candidate_id = :c", c=old)

    async with async_session() as db:
        dry = await purge_expired(db, dry_run=True)
    assert (dry.resumes, dry.transcripts, dry.proctoring_events) == (1, 1, 1)
    assert (await _sql("SELECT count(*) FROM messages")).scalar_one() == 1  # dry run changed nothing

    async with async_session() as db:
        counts = await purge_expired(db)
        await db.commit()
    assert (counts.resumes, counts.messages, counts.proctoring_events) == (1, 1, 1)
    resumes = dict((await _sql("SELECT name, resume_text FROM candidates")).all())
    assert resumes == {"Old": None, "Fresh": "fresh resume"}
    profiles = dict((await _sql("SELECT name, resume_profile FROM candidates")).all())
    assert profiles["Old"] == {} and profiles["Fresh"] != {}
    assert (await _sql("SELECT count(*) FROM messages")).scalar_one() == 0

    monkeypatch.setattr(get_settings(), "retention_resume_days", 0)  # 0 disables a category
    await _sql("UPDATE candidates SET resume_text = 'kept', created_at = now() - interval '9999 days'")
    async with async_session() as db:
        assert (await purge_expired(db)).resumes == 0
