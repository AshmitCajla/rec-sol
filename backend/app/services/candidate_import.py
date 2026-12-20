"""Candidate spreadsheet import (CSV / XLSX): parse, detect columns, validate, and report every row.

Stateless by design: preview and commit both parse the uploaded file on the server, so the recruiter's browser
never supplies the rows that get written. Nothing is silently dropped: every row comes back as valid, warning,
duplicate or invalid with its reasons, and existing candidates are never overwritten.

Resume links in a sheet are stored as text and never fetched by the server (no outbound requests to
spreadsheet-supplied URLs).
"""
import csv
import io
import re
import zipfile
from dataclasses import dataclass, field

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLS = 60
MAX_CELL = 500

FIELDS = ("name", "first_name", "last_name", "email", "phone", "experience", "college", "resume", "location",
          "current_company", "linkedin")
SYNONYMS = {
    "name": ["name", "full name", "candidate", "candidate name", "applicant", "applicant name", "student name"],
    "first_name": ["first name", "firstname", "given name", "fname"],
    "last_name": ["last name", "lastname", "surname", "family name", "lname"],
    "email": ["email", "e mail", "mail", "email address", "email id", "mail id", "candidate email"],
    "phone": ["phone", "mobile", "phone number", "mobile number", "contact", "contact number", "cell", "whatsapp"],
    "experience": ["experience", "exp", "years", "yoe", "years of experience", "total experience", "work experience",
                   "experience years", "experience in years"],
    "college": ["college", "university", "institute", "institution", "school", "education", "college name",
                "degree college"],
    "resume": ["resume", "cv", "resume link", "cv link", "resume url", "cv url", "resume file"],
    "location": ["location", "city", "current location", "place"],
    "current_company": ["company", "current company", "employer", "current employer", "organisation", "organization"],
    "linkedin": ["linkedin", "linkedin url", "linkedin profile"],
}
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class ImportError_(ValueError):
    pass


def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (h or "").lower())).strip()


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    # Control characters (line breaks inside a cell, NUL, tabs) are never meaningful in these fields.
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(v)).split())[:MAX_CELL]


def read_table(data: bytes, filename: str) -> tuple[list[str], list[list[str]]]:
    """Returns (headers, rows). Raises ImportError_ with a message a recruiter can act on."""
    if not data:
        raise ImportError_("The file is empty.")
    if len(data) > MAX_FILE_BYTES:
        raise ImportError_("The file is larger than 5 MB. Split it into smaller files.")
    name = (filename or "").lower()
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ImportError_("Old Excel files (.xls) are not supported. Open it and save as .xlsx or .csv.")
    if data[:2] == b"PK":
        rows = _read_xlsx(data)
    elif name.endswith((".xlsx", ".xlsm")):
        raise ImportError_("This file is not a valid Excel workbook.")
    else:
        rows = _read_csv(data)
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        raise ImportError_("No rows were found in the file.")
    headers = [h or f"Column {i + 1}" for i, h in enumerate(rows[0][:MAX_COLS])]
    body = [(r + [""] * len(headers))[:len(headers)] for r in rows[1:]]
    if len(body) > MAX_ROWS:
        raise ImportError_(f"The file has {len(body)} rows; the limit is {MAX_ROWS} per import.")
    return headers, body


def _read_csv(data: bytes) -> list[list[str]]:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if "\x00" in text[:2000]:
        raise ImportError_("This does not look like a CSV or Excel file.")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [[_cell(c) for c in row[:MAX_COLS]] for row in csv.reader(io.StringIO(text), dialect)]


def _read_xlsx(data: bytes) -> list[list[str]]:
    from openpyxl import load_workbook
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            # Zip-bomb guard: refuse workbooks that expand to something absurd.
            if sum(i.file_size for i in z.infolist()) > 100 * 1024 * 1024:
                raise ImportError_("The workbook is too large when uncompressed.")
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except ImportError_:
        raise
    except Exception:
        raise ImportError_("This file is not a valid Excel workbook.")
    ws = wb.worksheets[0]
    rows = []
    for row in ws.iter_rows(values_only=True, max_col=MAX_COLS):
        rows.append([_cell(c) for c in row])
        if len(rows) > MAX_ROWS + 1:
            break
    wb.close()
    return rows


def suggest_mapping(headers: list[str]) -> dict[str, int | None]:
    """Field -> column index. Exact synonym matches first, then containment."""
    normed = [_norm(h) for h in headers]
    mapping: dict[str, int | None] = {f: None for f in FIELDS}
    used: set[int] = set()
    for exact in (True, False):
        for f in FIELDS:
            if mapping[f] is not None:
                continue
            for i, h in enumerate(normed):
                if i in used or not h:
                    continue
                hit = h in SYNONYMS[f] if exact else any(s in h for s in SYNONYMS[f] if len(s) > 3)
                if hit:
                    mapping[f] = i
                    used.add(i)
                    break
    return mapping  # a full-name column, when present, wins over first/last name at validation


def clean_mapping(raw: dict | None, headers: list[str]) -> dict[str, int | None]:
    if not raw:
        return suggest_mapping(headers)
    out: dict[str, int | None] = {f: None for f in FIELDS}
    for f in FIELDS:
        v = raw.get(f)
        if isinstance(v, int) and 0 <= v < len(headers):
            out[f] = v
    return out


@dataclass
class Row:
    row: int  # 1-based spreadsheet row number (header is row 1)
    values: dict
    extra: dict
    status: str = "valid"  # valid | warning | duplicate | invalid
    issues: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"row": self.row, "values": self.values, "status": self.status, "issues": self.issues}


def _experience(v: str) -> float | None:
    m = re.search(r"\d+(\.\d+)?", v or "")
    if not m:
        return None
    years = float(m.group())
    if re.search(r"month", v, re.I):
        years = round(years / 12, 1)
    return years if 0 <= years <= 60 else None


def validate(headers: list[str], body: list[list[str]], mapping: dict[str, int | None],
             existing_emails: set[str]) -> list[Row]:
    get = lambda r, f: r[mapping[f]].strip() if mapping.get(f) is not None else ""  # noqa: E731
    mapped_cols = {i for i in mapping.values() if i is not None}
    seen: dict[str, int] = {}
    out: list[Row] = []
    for n, r in enumerate(body, start=2):
        name = get(r, "name") or " ".join(x for x in (get(r, "first_name"), get(r, "last_name")) if x)
        email = get(r, "email").lower()
        phone = get(r, "phone")
        exp_raw = get(r, "experience")
        values = {"name": name, "email": email, "phone": phone, "experience": exp_raw,
                  "experience_years": _experience(exp_raw), "college": get(r, "college"), "resume": get(r, "resume"),
                  "location": get(r, "location"), "current_company": get(r, "current_company"),
                  "linkedin": get(r, "linkedin")}
        extra = {headers[i]: r[i] for i in range(len(headers)) if i not in mapped_cols and r[i]}
        row = Row(n, values, extra)
        if not name:
            row.status, row.issues = "invalid", ["Missing name"]
        if email and not EMAIL_RE.match(email):
            row.status = "invalid"
            row.issues.append(f"Invalid email address '{email}'")
        if row.status != "invalid":
            if not email:
                row.status = "warning"
                row.issues.append("No email: the invitation link must be shared manually")
            elif email in existing_emails:
                row.status = "duplicate"
                row.issues.append("Already a candidate for this job (not changed)")
            elif email in seen:
                row.status = "duplicate"
                row.issues.append(f"Same email as row {seen[email]}")
            if phone and len(re.sub(r"\D", "", phone)) not in range(7, 16):
                row.issues.append("Phone number looks incomplete")
                row.status = "warning" if row.status == "valid" else row.status
            if exp_raw and values["experience_years"] is None:
                row.issues.append("Experience could not be read as a number of years")
                row.status = "warning" if row.status == "valid" else row.status
            if values["resume"] and not re.match(r"^https?://", values["resume"]):
                row.issues.append("Resume is not a link; stored as text")
        if email and email not in seen:
            seen[email] = n
        out.append(row)
    return out


def counts(rows: list[Row]) -> dict:
    c = {"total": len(rows), "valid": 0, "warning": 0, "duplicate": 0, "invalid": 0}
    for r in rows:
        c[r.status] += 1
    c["importable"] = c["valid"] + c["warning"]
    return c
