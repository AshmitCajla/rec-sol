"""Recruiter sessions (httpOnly refresh cookie, revocation), team invitations, RBAC and dashboard metrics."""
import uuid
import pytest
from tests.conftest import register, create_interview, invited_candidate

pytestmark = pytest.mark.asyncio(loop_scope="session")
XRW = {"X-Requested-With": "rec-sol"}


async def _register_raw(client, email=None):
    email = email or f"hr-{uuid.uuid4().hex[:8]}@example.com"
    r = await client.post("/api/auth/register", json={"email": email, "name": "HR", "password": "password123",
                                                      "organization_name": "Acme"})
    assert r.status_code == 200, r.text
    return r, email


async def test_refresh_cookie_is_httponly_and_needs_csrf_header(client):
    r, _ = await _register_raw(client)
    cookie = r.headers.get("set-cookie", "")
    assert "rs_refresh=" in cookie and "HttpOnly" in cookie and "Path=/api/auth" in cookie
    assert "samesite=lax" in cookie.lower()
    # Cookie alone (a cross-site form post could send it) is refused without the custom header.
    assert (await client.post("/api/auth/refresh")).status_code == 403
    r2 = await client.post("/api/auth/refresh", headers=XRW)
    assert r2.status_code == 200 and r2.json()["access_token"]
    # A page script can trigger a cookie refresh, but must not be able to read a long-lived refresh token.
    assert r2.json().get("refresh_token") is None
    me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {r2.json()['access_token']}"})
    assert me.status_code == 200



async def test_signed_out_refresh_token_cannot_be_replayed(client):
    r, _ = await _register_raw(client)
    stolen = r.json()["refresh_token"]  # e.g. a copy of the cookie taken before sign-out
    assert (await client.post("/api/auth/logout")).status_code == 200
    client.cookies.clear()
    assert (await client.post("/api/auth/refresh", json={"refresh_token": stolen})).status_code == 401


async def test_rotated_refresh_token_reuse_revokes_all_sessions(client, monkeypatch):
    from app import refresh_tokens
    r, _ = await _register_raw(client)
    client.cookies.clear()
    old = r.json()["refresh_token"]
    first = await client.post("/api/auth/refresh", json={"refresh_token": old})
    assert first.status_code == 200
    # Two tabs refreshing at the same moment present the same token: allowed within the grace window.
    assert (await client.post("/api/auth/refresh", json={"refresh_token": old})).status_code == 200
    # Long after rotation, the old token comes back: a replayed copy. Every session ends.
    monkeypatch.setattr(refresh_tokens, "REUSE_GRACE_SECONDS", -1)
    assert (await client.post("/api/auth/refresh", json={"refresh_token": old})).status_code == 401
    newest = first.json()["refresh_token"]
    assert (await client.post("/api/auth/refresh", json={"refresh_token": newest})).status_code == 401
    h = {"Authorization": f"Bearer {first.json()['access_token']}"}
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401

async def test_logout_clears_cookie_and_logout_all_revokes_tokens(client):
    r, _ = await _register_raw(client)
    access, refresh = r.json()["access_token"], r.json()["refresh_token"]
    h = {"Authorization": f"Bearer {access}"}
    assert (await client.post("/api/auth/logout")).status_code == 200
    client.cookies.clear()
    assert (await client.post("/api/auth/refresh", headers=XRW)).status_code == 401
    assert (await client.post("/api/auth/logout-all", headers=h)).status_code == 200
    # Every token issued before is now dead, access and refresh alike.
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401
    assert (await client.post("/api/auth/refresh", json={"refresh_token": refresh})).status_code == 401


async def test_team_invitation_join_and_rbac(client):
    admin = await register(client)
    r = await client.post("/api/org/invitations", json={"email": "new.recruiter@example.com", "role": "recruiter"},
                          headers=admin)
    assert r.status_code == 200, r.text
    token = r.json()["invite_link"].rsplit("/", 1)[-1]
    info = (await client.get(f"/api/auth/team-invite/{token}")).json()
    assert info["email"] == "new.recruiter@example.com" and info["role"] == "recruiter"
    r = await client.post(f"/api/auth/team-invite/{token}/accept", json={"name": "Rae", "password": "password123"})
    assert r.status_code == 200
    rec = {"Authorization": f"Bearer {r.json()['access_token']}"}
    # One-time link.
    assert (await client.post(f"/api/auth/team-invite/{token}/accept",
                              json={"name": "X", "password": "password123"})).status_code == 404
    # Joined the same org (not a new one), as a recruiter: can read, cannot change access or settings.
    members = (await client.get("/api/org/members", headers=rec)).json()
    assert len(members) == 2
    assert (await client.patch("/api/org/settings", json={"recording_retention_days": 3}, headers=rec)).status_code == 403
    assert (await client.post("/api/org/invitations", json={"email": "z@example.com"}, headers=rec)).status_code == 403
    assert (await client.get("/api/org/invitations", headers=rec)).status_code == 403

    # Admin deactivates the recruiter: their sessions die at once.
    rid = next(m["id"] for m in members if m["email"] == "new.recruiter@example.com")
    assert (await client.patch(f"/api/org/members/{rid}", json={"is_active": False}, headers=admin)).status_code == 200
    assert (await client.get("/api/auth/me", headers=rec)).status_code == 401


async def test_last_admin_cannot_be_demoted_and_other_orgs_are_invisible(client):
    admin = await register(client)
    me = (await client.get("/api/auth/me", headers=admin)).json()
    r = await client.patch(f"/api/org/members/{me['id']}", json={"role": "recruiter"}, headers=admin)
    assert r.status_code == 409
    other = await register(client, org="Other")
    r = await client.patch(f"/api/org/members/{me['id']}", json={"is_active": False}, headers=other)
    assert r.status_code == 404


async def test_retention_setting_is_capped_at_ten_days(client):
    admin = await register(client)
    assert (await client.patch("/api/org/settings", json={"recording_retention_days": 11},
                               headers=admin)).status_code == 422
    r = await client.patch("/api/org/settings", json={"recording_retention_days": 3}, headers=admin)
    assert r.status_code == 200 and r.json()["recording"]["retention_days"] == 3
    audit = (await client.get("/api/org/audit", headers=admin)).json()
    items = audit["items"] if isinstance(audit, dict) else audit
    assert any(a["action"] == "org_settings_updated" for a in items)


async def test_dashboard_metrics_and_candidate_search(client):
    hr = await register(client)
    iv = await create_interview(client, hr, title="Platform Engineer")
    await invited_candidate(client, hr, iv["id"], name="Zara Khan")
    await invited_candidate(client, hr, iv["id"], name="Arjun Mehta")
    other = await register(client, org="Other")
    oiv = await create_interview(client, other)
    await invited_candidate(client, other, oiv["id"], name="Hidden Person")

    d = (await client.get("/api/dashboard", headers=hr)).json()
    assert d["total_candidates"] == 2 and d["active_jobs"] >= 1
    assert d["withdrawn"] == 0 and d["pending_evaluation"] == 0
    assert isinstance(d["recent_activity"], list) and d["recent_activity"]

    r = await client.get("/api/candidates", params={"q": "zara"}, headers=hr)
    assert r.status_code == 200 and r.headers["x-total-count"] == "1"
    assert [c["name"] for c in r.json()["items"]] == ["Zara Khan"]
    page = (await client.get("/api/candidates", params={"sort": "name", "order": "asc", "limit": 1},
                             headers=hr)).json()
    assert page["total"] == 2 and [c["name"] for c in page["items"]] == ["Arjun Mehta"]
    page2 = (await client.get("/api/candidates", params={"sort": "name", "order": "asc", "limit": 1, "offset": 1},
                              headers=hr)).json()
    assert [c["name"] for c in page2["items"]] == ["Zara Khan"]
    # Tenant isolation: the other org's candidate never appears.
    assert (await client.get("/api/candidates", params={"q": "Hidden"}, headers=hr)).json()["total"] == 0
    assert (await client.get("/api/candidates", headers={"Authorization": "Bearer nope"})).status_code == 401


async def test_login_unknown_email_and_wrong_password_look_the_same(client):
    _, email = await _register_raw(client)
    wrong = await client.post("/api/auth/login", json={"email": email, "password": "not-the-password"})
    unknown = await client.post("/api/auth/login", json={"email": f"nobody-{uuid.uuid4().hex[:6]}@example.com",
                                                         "password": "not-the-password"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    ok = await client.post("/api/auth/login", json={"email": email.upper(), "password": "password123"})
    assert ok.status_code == 200 and ok.json()["access_token"]


async def test_register_rejects_oversized_or_malformed_input(client):
    base = {"name": "HR", "password": "password123", "organization_name": "Acme"}
    assert (await client.post("/api/auth/register", json={**base, "email": "not-an-email"})).status_code == 422
    assert (await client.post("/api/auth/register", json={**base, "email": f"a{uuid.uuid4().hex[:6]}@example.com",
                                                         "password": "x" * 500})).status_code == 422
    assert (await client.post("/api/auth/register", json={**base, "email": f"b{uuid.uuid4().hex[:6]}@example.com",
                                                         "name": "n" * 1000})).status_code == 422


def test_existing_passlib_hashes_still_verify():
    from app.auth import verify_password, hash_password
    # Produced by passlib 1.7.4 + bcrypt 4.0.1 (the previous stack) for "password123".
    legacy = "$2b$12$jQ4CZ619.qvWucD..ltU5ecy5/ZdQGDBbEo1cTky/mLfuEpbGUZpK"
    assert verify_password("password123", hash_password("password123"))
    assert not verify_password("wrong", hash_password("password123"))
    assert verify_password("x" * 100, hash_password("x" * 72))  # bcrypt reads 72 bytes, as passlib did
    assert verify_password("password123", legacy) and not verify_password("password124", legacy)
    assert not verify_password("password123", "not-a-bcrypt-hash")  # a corrupt hash fails closed, never raises
