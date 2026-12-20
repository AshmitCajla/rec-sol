"""Test harness: dedicated database (recsol_test) migrated from empty, Redis DB 15, mock LLM.

Never points at the development database. TEST_DATABASE_URL must contain "test".
"""
import asyncio
import os
import socket
import subprocess
import uuid
from pathlib import Path

TEST_DB_URL = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://ashmitcajla@localhost:5433/recsol_test")
assert "test" in TEST_DB_URL.rsplit("/", 1)[-1], "Refusing to run tests against a non-test database"

os.environ.update({
    "DATABASE_URL": TEST_DB_URL,
    "REDIS_URL": os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15"),
    "ENVIRONMENT": "test",
    "LLM_PROVIDER": "mock",
    "JWT_SECRET_KEY": "test-secret-key-that-is-long-enough-123456",
    "GNANI_API_KEY": "",
    "GROQ_API_KEY": "",
    "OPENROUTER_API_KEY": "",
})

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
import uvicorn  # noqa: E402
from sqlalchemy import text  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]


def pytest_sessionstart(session):
    subprocess.run([str(BACKEND / "venv/bin/alembic"), "downgrade", "base"], cwd=BACKEND, check=True,
                   capture_output=True)
    subprocess.run([str(BACKEND / "venv/bin/alembic"), "upgrade", "head"], cwd=BACKEND, check=True,
                   capture_output=True)


from app.main import app  # noqa: E402
from app.database import engine  # noqa: E402
from app.redis_client import get_redis  # noqa: E402

TABLES = ["campaign_reports", "candidate_decisions", "candidate_notes", "candidate_import_rows", "import_attachments", "consent_records", "team_invitations", "recording_chunks", "recording_segments", "assessment_overrides", "turn_metrics", "email_messages", "resume_uploads", "recruiter_reviews", "evaluation_evidence", "evaluations", "proctoring_violations", "messages",
          "conversations", "candidates", "candidate_imports", "candidate_batches", "audit_logs", "blueprint_versions", "interviews", "users",
          "organizations"]


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def clean_state():
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {', '.join(TABLES)} CASCADE"))
    await get_redis().flushdb()
    yield


@pytest_asyncio.fixture(loop_scope="session")
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def live_server():
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    yield f"127.0.0.1:{port}"
    server.should_exit = True
    await task


async def register(client, email=None, org="Acme"):
    email = email or f"hr-{uuid.uuid4().hex[:8]}@example.com"
    r = await client.post("/api/auth/register", json={"email": email, "name": "HR", "password": "password123",
                                                      "organization_name": org})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def create_interview(client, headers, approve=True, **overrides):
    body = {"title": "Backend Screen", "role": "Backend Developer", "company": "Acme",
            "criteria": ["APIs", "Databases"], **overrides}
    r = await client.post("/api/interviews", json=body, headers=headers)
    assert r.status_code == 200, r.text
    iv = r.json()
    if approve:
        r = await client.post(f"/api/interviews/{iv['id']}/blueprint/approve", headers=headers)
        assert r.status_code == 200, r.text
        iv = {**r.json(), "share_link": iv["share_link"]}
    return iv


async def invited_candidate(client, headers, interview_id, name="Asha Rao", consent=True):
    r = await client.post(f"/api/interviews/{interview_id}/candidates/add", json={"name": name, "email": "a@x.io"},
                          headers=headers)
    assert r.status_code == 200, r.text
    invite_token = r.json()["invite_link"].rsplit("/", 1)[-1]
    r = await client.post(f"/api/candidates/by-invite/{invite_token}/session")
    assert r.status_code == 200, r.text
    session = r.json()
    cheaders = {"Authorization": f"Bearer {session['session_token']}"}
    if consent:
        r = await client.post(f"/api/candidates/{session['candidate_id']}/consent", headers=cheaders)
        assert r.status_code == 200, r.text
    return session["candidate_id"], session["session_token"], invite_token
