"""Spreadsheet import: column detection, validation, duplicates, no overwrite, bad files, export, isolation."""
import io
import json
import pytest
from openpyxl import Workbook
from tests.conftest import register, create_interview

pytestmark = pytest.mark.asyncio(loop_scope="session")

CSV = (
    "Candidate Name,E-mail Address,Mobile Number,Total Experience,University,Notice Period\n"
    "Asha Rao,asha@example.com,+91 98765 43210,3 years,IIT Delhi,30 days\n"
    "Ben Ode,ben@example,123,lots,,\n"            # invalid email
    ",nobody@example.com,,,,\n"                     # missing name
    "Asha Again,ASHA@example.com,,,,\n"             # duplicate of row 2 (case-insensitive)
    "Chen Li,,9876543210,18 months,NIT,\n"          # no email -> warning
    "=cmd|' /C calc'!A0,eve@example.com,,2,,\n"     # formula text: imported as plain text, neutralised on export
)


def _xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["First Name", "Last Name", "Email", "YOE"])
    ws.append(["Dev", "Patel", "dev@example.com", 4])
    ws.append(["Mia", "Wong", "mia@example.com", 1.5])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def test_preview_detects_columns_and_validates(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    r = await client.post(f"/api/interviews/{iv['id']}/imports/preview", headers=hr,
                          files={"file": ("candidates.csv", CSV.encode(), "text/csv")})
    assert r.status_code == 200, r.text
    d = r.json()
    m = d["mapping"]
    assert (m["name"], m["email"], m["phone"], m["experience"], m["college"]) == (0, 1, 2, 3, 4)
    by_row = {x["row"]: x for x in d["rows"]}
    assert by_row[2]["status"] == "valid" and by_row[2]["values"]["experience_years"] == 3
    assert by_row[3]["status"] == "invalid" and "Invalid email" in by_row[3]["issues"][0]
    assert by_row[4]["status"] == "invalid" and by_row[4]["issues"] == ["Missing name"]
    assert by_row[5]["status"] == "duplicate" and "row 2" in by_row[5]["issues"][0]
    assert by_row[6]["status"] == "warning" and by_row[6]["values"]["experience_years"] == 1.5
    assert d["counts"] == {"total": 6, "valid": 2, "warning": 1, "duplicate": 1, "invalid": 2, "importable": 3}


async def test_commit_never_overwrites_and_reports_skips(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    await client.post(f"/api/interviews/{iv['id']}/candidates/add", json={"name": "Existing Asha", "email": "asha@example.com"}, headers=hr)
    r = await client.post(f"/api/interviews/{iv['id']}/imports/commit", headers=hr,
                          files={"file": ("c.csv", CSV.encode(), "text/csv")})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["created"] == 2  # Chen (warning) + the formula-text row; Asha already exists
    assert {s["row"] for s in d["skipped"]} == {2, 3, 4, 5}
    cands = (await client.get(f"/api/interviews/{iv['id']}/candidates", headers=hr)).json()
    names = sorted(c["name"] for c in cands)
    assert "Existing Asha" in names and "Asha Rao" not in names  # existing record untouched
    chen = next(c for c in cands if c["name"] == "Chen Li")
    assert chen["stage"] == "reviewed"

    # Export neutralises formula-looking cells.
    r = await client.get(f"/api/interviews/{iv['id']}/candidates/export", headers=hr)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "'=cmd" in r.text and "Chen Li" in r.text

    # Other organisations cannot import into or export this job.
    other = await register(client)
    assert (await client.get(f"/api/interviews/{iv['id']}/candidates/export", headers=other)).status_code == 404
    assert (await client.post(f"/api/interviews/{iv['id']}/imports/preview", headers=other,
                              files={"file": ("c.csv", CSV.encode(), "text/csv")})).status_code == 404


async def test_xlsx_first_last_name_and_manual_mapping(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    r = await client.post(f"/api/interviews/{iv['id']}/imports/preview", headers=hr,
                          files={"file": ("c.xlsx", _xlsx(), "application/octet-stream")})
    d = r.json()
    assert [x["values"]["name"] for x in d["rows"]] == ["Dev Patel", "Mia Wong"]
    assert d["rows"][0]["values"]["experience_years"] == 4
    # Manual mapping overrides detection (map experience off).
    mapping = {**d["mapping"], "experience": None}
    r = await client.post(f"/api/interviews/{iv['id']}/imports/commit", headers=hr, data={"mapping": json.dumps(mapping)},
                          files={"file": ("c.xlsx", _xlsx(), "application/octet-stream")})
    assert r.json()["created"] == 2


async def test_rejects_bad_files(client):
    hr = await register(client)
    iv = await create_interview(client, hr)
    url = f"/api/interviews/{iv['id']}/imports/preview"
    xls = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100
    r = await client.post(url, headers=hr, files={"file": ("old.xls", xls, "application/vnd.ms-excel")})
    assert r.status_code == 422 and ".xlsx" in r.json()["detail"]
    r = await client.post(url, headers=hr, files={"file": ("fake.xlsx", b"PK\x03\x04garbage", "application/octet-stream")})
    assert r.status_code == 422
    r = await client.post(url, headers=hr, files={"file": ("empty.csv", b"", "text/csv")})
    assert r.status_code == 422
    r = await client.post(url, headers=hr, files={"file": ("big.csv", b"a,b\n" + b"x,y\n" * 2_000_000, "text/csv")})
    assert r.status_code == 422 and "5 MB" in r.json()["detail"]


def test_cells_lose_control_characters_and_subjects_stay_single_line():
    from app.services.candidate_import import _cell
    from app.services.email_service import queue_email
    assert _cell("Asha\r\nBcc: x@example.com\t ") == "Asha Bcc: x@example.com"

    class _DB:
        def add(self, m):
            self.m = m
    db = _DB()
    queue_email(db, org_id=None, to_email=" a@x.io ", subject="Interview\r\nBcc: v@x.io", body="b", kind="invitation",
                link=None)
    assert db.m.subject == "Interview Bcc: v@x.io" and db.m.to_email == "a@x.io"
