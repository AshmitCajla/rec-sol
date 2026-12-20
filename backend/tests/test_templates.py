"""Reusable interview templates: save, reuse, duplicate, edit, never retroactive, organisation-scoped."""
import pytest
from tests.conftest import register, create_interview

pytestmark = pytest.mark.asyncio(loop_scope="session")


async def test_template_lifecycle_never_changes_existing_interviews(client):
    hr = await register(client)
    iv = await create_interview(client, hr, time_budget_minutes=25, department="Platform", question_mode="standardized")
    r = await client.post("/api/templates", json={"name": "Backend screen", "interview_id": iv["id"]}, headers=hr)
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["questions"] == len(iv["question_bank"]) and t["time_budget_minutes"] == 25 and t["version"] == 1

    job = await client.post(f"/api/templates/{t['id']}/interviews", json={"title": "Backend Q3", "company": "Acme"},
                            headers=hr)
    assert job.status_code == 200, job.text
    job = job.json()
    assert job["blueprint_status"] == "draft"  # still reviewed and approved by a recruiter
    assert job["time_budget_minutes"] == 25 and job["department"] == "Platform" and job["question_mode"] == "standardized"
    assert [q["question"] for q in job["question_bank"]] == [q["question"] for q in iv["question_bank"]]

    edited = await client.patch(f"/api/templates/{t['id']}", json={"payload": {"time_budget_minutes": 45}}, headers=hr)
    assert edited.status_code == 200 and edited.json()["version"] == 2 and edited.json()["time_budget_minutes"] == 45
    after = (await client.get(f"/api/interviews/{job['id']}", headers=hr)).json()
    assert after["time_budget_minutes"] == 25  # the job created earlier is untouched

    bad = await client.patch(f"/api/templates/{t['id']}", json={"payload": {"time_budget_minutes": 500}}, headers=hr)
    assert bad.status_code == 422
    dup = (await client.post(f"/api/templates/{t['id']}/duplicate", headers=hr)).json()
    assert dup["name"] == "Backend screen (copy)" and dup["id"] != t["id"] and dup["time_budget_minutes"] == 45
    names = [x["name"] for x in (await client.get("/api/templates", headers=hr)).json()]
    assert names == ["Backend screen", "Backend screen (copy)"]
    assert (await client.delete(f"/api/templates/{dup['id']}", headers=hr)).status_code == 200
    assert [x["name"] for x in (await client.get("/api/templates", headers=hr)).json()] == ["Backend screen"]

    other = await register(client)
    assert (await client.get(f"/api/templates/{t['id']}", headers=other)).status_code == 404
    assert (await client.post(f"/api/templates/{t['id']}/interviews", json={"title": "x"}, headers=other)).status_code == 404
    assert (await client.post("/api/templates", json={"name": "steal", "interview_id": iv["id"]}, headers=other)).status_code == 404
    assert (await client.get("/api/templates", headers=other)).json() == []
