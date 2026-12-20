"""Candidate spreadsheet reading, column detection and row validation.

Supports .csv (UTF-8/UTF-8-BOM/UTF-16/cp1252), .xlsx (openpyxl, read-only, formulas read as cached values) and
legacy .xls (xlrd). Column names and order are never assumed: the header row is located heuristically, each column
is scored against known synonyms for every field, and the recruiter confirms or edits the mapping before anything
is imported. Spreadsheet contents are untrusted: cells are length-capped, formulas are never evaluated, and values
that look like spreadsheet formulas are neutralised on export (see `safe_cell`).
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field

MAX_SHEET_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20_000
MAX_COLUMNS = 60
MAX_CELL_CHARS = 1000
HEADER_SCAN_ROWS = 15

FIELDS = ("name", "first_name", "last_name", "email", "phone", "resume", "experience", "college", "location",
          "current_company", "notes")
REQUIRED_FIELDS = ("email",)  # plus a name (full name, or first/last)

SYNONYMS: dict[str, list[str]] = {
    "name": ["candidate name", "full name", "name", "applicant name", "applicant", "candidate", "student name",
             "name of candidate", "candidate full name"],
    "first_name": ["first name", "firstname", "given name", "fname"],
    "last_name": ["last name", "lastname", "surname", "family name", "lname"],
    "email": ["email", "e-mail", "email address", "email id", "mail", "mail id", "e mail", "candidate email",
              "personal email"],
    "phone": ["phone", "phone number", "mobile", "mobile number", "contact", "contact number", "cell", "telephone",
              "mobile no", "phone no", "whatsapp", "contact no"],
    "resume": ["resume", "cv", "resume/cv", "resume file", "cv file", "resume link", "cv link", "attachment",
               "resume url", "resume filename", "curriculum vitae"],
    "experience": ["experience", "years of experience", "total experience", "exp", "work experience", "yoe",
                   "experience years", "experience (years)", "total exp"],
    "college": ["college", "university", "institute", "institution", "school", "college name", "education",
                "alma mater", "degree college"],
    "location": ["location", "city", "current location", "place"],
    "current_company": ["current company", "company", "employer", "current employer", "organisation",
                        "organization"],
    "notes": ["notes", "remarks", "comments", "comment"],
}

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                      r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
RESUME_EXTS = (".pdf", ".docx")


class SheetError(ValueError):
    """The file cannot be read as a candidate sheet (shown to the recruiter as-is)."""


@dataclass
class Sheet:
    file_type: str
    sheet_name: str | None
    rows: list[list[str]]  # every row, as text, header included
    warnings: list[str] = field(default_factory=list)


# ---------- reading ----------

def sniff_sheet(filename: str, data: bytes) -> str:
    name = (filename or "").lower()
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "xl/workbook.xml" in z.namelist():
                    return "xlsx"
        except zipfile.BadZipFile:
            pass
        raise SheetError("This ZIP file is not an Excel workbook. Upload .xlsx, .xls or .csv")
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "xls"
    if name.endswith((".csv", ".txt", ".tsv")) or _looks_like_text(data):
        return "csv"
    raise SheetError("Unsupported file. Upload an Excel workbook (.xlsx or .xls) or a CSV file")


def _looks_like_text(data: bytes) -> bool:
    head = data[:4096]
    if head.startswith((b"\xff\xfe", b"\xfe\xff", b"\xef\xbb\xbf")):
        return True
    return b"\x00" not in head and sum(b < 9 for b in head) == 0


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return str(int(value))  # phone numbers stored as numbers come back as 9876543210.0
        return repr(value)
    text = str(value).replace("\x00", "")
    return re.sub(r"[ \t\r\n]+", " ", text).strip()[:MAX_CELL_CHARS]


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(enc)
            if enc == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def _read_csv(data: bytes) -> list[list[str]]:
    text = _decode(data)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = []
    for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if i > MAX_ROWS + HEADER_SCAN_ROWS:
            raise SheetError(f"The file has more than {MAX_ROWS:,} rows. Split it into smaller files")
        rows.append([_cell(c) for c in row[:MAX_COLUMNS]])
    return rows


def _read_xlsx(data: bytes) -> tuple[list[list[str]], str | None, list[str]]:
    import openpyxl
    warnings = []
    try:
        # read_only streams rows; data_only returns cached results of formulas instead of the formulas.
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # malformed workbook
        raise SheetError(f"Could not read the Excel file ({type(e).__name__}). Re-save it in Excel and try again")
    try:
        sheet = _pick_sheet(wb.worksheets, lambda ws: ws.max_row or 0)
        if len(wb.worksheets) > 1:
            warnings.append(f"The workbook has {len(wb.worksheets)} sheets; only '{sheet.title}' was read")
        rows = []
        for i, row in enumerate(sheet.iter_rows(values_only=True)):
            if i > MAX_ROWS + HEADER_SCAN_ROWS:
                raise SheetError(f"The sheet has more than {MAX_ROWS:,} rows. Split it into smaller files")
            rows.append([_cell(c) for c in row[:MAX_COLUMNS]])
        return rows, sheet.title, warnings
    finally:
        wb.close()


def _read_xls(data: bytes) -> tuple[list[list[str]], str | None, list[str]]:
    try:
        import xlrd
    except ImportError:  # optional dependency
        raise SheetError("Legacy .xls files are not supported on this server. Save the file as .xlsx or .csv")
    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True)
    except Exception as e:
        raise SheetError(f"Could not read the .xls file ({type(e).__name__}). Save it as .xlsx and try again")
    sheets = [book.sheet_by_index(i) for i in range(book.nsheets)]
    sheet = _pick_sheet(sheets, lambda s: s.nrows)
    warnings = [f"The workbook has {book.nsheets} sheets; only '{sheet.name}' was read"] if book.nsheets > 1 else []
    if sheet.nrows > MAX_ROWS + HEADER_SCAN_ROWS:
        raise SheetError(f"The sheet has more than {MAX_ROWS:,} rows. Split it into smaller files")
    rows = [[_cell(sheet.cell_value(r, c)) for c in range(min(sheet.ncols, MAX_COLUMNS))] for r in range(sheet.nrows)]
    return rows, sheet.name, warnings


def _pick_sheet(sheets, size):
    """The first sheet that has data (workbooks often start with an empty or instructions sheet)."""
    for s in sheets:
        if (size(s) or 0) > 1:
            return s
    return sheets[0]


def read_sheet(filename: str, data: bytes) -> Sheet:
    if not data:
        raise SheetError("The file is empty")
    if len(data) > MAX_SHEET_BYTES:
        raise SheetError(f"The file is larger than {MAX_SHEET_BYTES // (1024 * 1024)} MB")
    file_type = sniff_sheet(filename, data)
    warnings: list[str] = []
    sheet_name = None
    if file_type == "csv":
        rows = _read_csv(data)
    elif file_type == "xlsx":
        rows, sheet_name, warnings = _read_xlsx(data)
    else:
        rows, sheet_name, warnings = _read_xls(data)
    # Drop fully empty trailing rows/columns.
    while rows and not any(rows[-1]):
        rows.pop()
    if not rows:
        raise SheetError("No rows were found in the file")
    return Sheet(file_type=file_type, sheet_name=sheet_name, rows=rows, warnings=warnings)


# ---------- header and column detection ----------

def _norm_header(h: str) -> str:
    h = h.lower().replace("_", " ").replace(".", " ")
    h = re.sub(r"[^a-z0-9/() +-]", " ", h)
    return re.sub(r"\s+", " ", h).strip()


def _header_score(header: str, fld: str) -> float:
    h = _norm_header(header)
    if not h:
        return 0.0
    best = 0.0
    for syn in SYNONYMS[fld]:
        if h == syn:
            return 1.0
        if re.search(rf"\b{re.escape(syn)}\b", h):
            best = max(best, 0.75 if len(syn) > 3 else 0.55)
    return best


def _content_score(values: list[str], fld: str) -> float:
    vals = [v for v in values if v][:50]
    if not vals:
        return 0.0
    if fld == "email":
        return sum(bool(EMAIL_RE.match(v)) for v in vals) / len(vals)
    if fld == "phone":
        return sum(normalise_phone(v)[0] is not None and "@" not in v for v in vals) / len(vals)
    if fld == "resume":
        return sum(v.lower().endswith(RESUME_EXTS) or v.lower().startswith(("http://", "https://"))
                   for v in vals) / len(vals)
    if fld == "experience":
        return sum(parse_experience(v)[1] is None for v in vals) / len(vals) * 0.6
    return 0.0


def find_header_row(rows: list[list[str]]) -> int:
    """Index of the row that looks most like a header (most cells matching a known field name)."""
    best, best_score = 0, -1.0
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        score = sum(max((_header_score(c, f) for f in FIELDS), default=0) for c in row if c)
        if score > best_score + 0.01:
            best, best_score = i, score
    return best


def detect_mapping(headers: list[str], sample_rows: list[list[str]]) -> dict[str, int]:
    """Best column per field: header synonyms first, then the shape of the values. Each column is used once."""
    columns = list(range(len(headers)))
    candidates = []
    for fld in FIELDS:
        for c in columns:
            values = [r[c] if c < len(r) else "" for r in sample_rows]
            score = _header_score(headers[c], fld)
            content = _content_score(values, fld)
            if fld in ("email", "phone", "resume", "experience"):
                score = max(score, content * 0.9) if score == 0 else min(1.0, score + content * 0.2)
            if score >= 0.5:
                candidates.append((score, fld, c))
    mapping: dict[str, int] = {}
    used: set[int] = set()
    for score, fld, c in sorted(candidates, key=lambda t: -t[0]):
        if fld not in mapping and c not in used:
            mapping[fld] = c
            used.add(c)
    if "name" in mapping and ("first_name" in mapping or "last_name" in mapping):
        # A full-name column wins; first/last are dropped so they cannot disagree.
        mapping.pop("first_name", None)
        mapping.pop("last_name", None)
    return mapping


def mapping_problems(mapping: dict[str, int], n_columns: int) -> list[str]:
    problems = []
    for fld, col in mapping.items():
        if fld not in FIELDS:
            problems.append(f"Unknown field '{fld}'")
        elif not isinstance(col, int) or not 0 <= col < n_columns:
            problems.append(f"Column for '{fld}' does not exist")
    cols = [c for c in mapping.values() if isinstance(c, int)]
    if len(cols) != len(set(cols)):
        problems.append("The same column is mapped to more than one field")
    if "email" not in mapping:
        problems.append("Map a column to Email: invitations are sent by email")
    if "name" not in mapping and "first_name" not in mapping:
        problems.append("Map a column to the candidate's name (full name, or first name)")
    return problems


# ---------- value normalisation ----------

def normalise_email(v: str) -> str | None:
    v = (v or "").strip().strip("<>").strip()
    if v.lower().startswith("mailto:"):
        v = v[7:]
    return v.lower() if v and EMAIL_RE.match(v) and len(v) <= 254 else None


def normalise_phone(v: str) -> tuple[str | None, str | None]:
    """(normalised, problem). Accepts +, spaces, dashes, dots, brackets; 7-15 digits (E.164 length)."""
    raw = (v or "").strip()
    if not raw:
        return None, None
    if re.search(r"[A-Za-z]", re.sub(r"(?i)\b(ext|x)\b\.?\s*\d+$", "", raw)):
        return None, "contains letters"
    digits = re.sub(r"\D", "", raw)
    if not 7 <= len(digits) <= 15:
        return None, f"has {len(digits)} digits (expected 7-15)"
    return ("+" if raw.startswith("+") else "") + digits, None


_FRESHER = re.compile(r"^(fresher|fresh graduate|graduate|entry[ -]level|none|nil|no experience|0)$", re.I)


def parse_experience(v: str) -> tuple[float | None, str | None]:
    """(years, problem). '2 years', '2.5', '18 months', '1 yr 6 months', 'Fresher' -> 0, '3-5 years' -> 3."""
    raw = (v or "").strip()
    if not raw:
        return None, None
    if _FRESHER.match(raw):
        return 0.0, None
    s = raw.lower()
    rng = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)?", s)
    if rng:  # a range: the lower bound is the only thing the sheet guarantees
        return float(rng.group(1)), None
    years = re.search(r"(\d+(?:\.\d+)?)\s*(?:\+\s*)?(?:years?|yrs?|y\b)", s)
    months = re.search(r"(\d+(?:\.\d+)?)\s*(?:months?|mos?|m\b)", s)
    if years or months:
        total = (float(years.group(1)) if years else 0) + (float(months.group(1)) / 12 if months else 0)
        return (round(total, 1), None) if total <= 60 else (None, "is not a plausible number of years")
    num = re.fullmatch(r"(\d+(?:\.\d+)?)\s*\+?", s)
    if num:
        val = float(num.group(1))
        return (val, None) if val <= 60 else (None, "is not a plausible number of years")
    return None, "could not be read as a number of years"


def resume_key(ref: str) -> str | None:
    """File-name key for matching a resume cell to an uploaded file ('C:\\cv\\Asha.PDF' -> 'asha.pdf')."""
    ref = (ref or "").strip()
    if not ref or ref.lower().startswith(("http://", "https://")):
        return None
    base = re.split(r"[\\/]", ref)[-1].strip().lower()
    return base or None


def safe_cell(value) -> str:
    """Neutralise spreadsheet formula injection in exported files (=, +, -, @, tab, CR at the start)."""
    s = "" if value is None else str(value)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s


# ---------- row validation ----------

@dataclass
class RowResult:
    row_number: int
    values: dict
    status: str  # valid | warning | invalid | duplicate
    errors: list[str]
    warnings: list[str]
    duplicate_of: str | None = None
    resume_ref: str | None = None


def validate_rows(rows: list[list[str]], header_index: int, mapping: dict[str, int],
                  existing_emails: set[str], existing_phones: set[str], attachment_keys: set[str]) -> list[RowResult]:
    """Validate every data row. Never drops a row: each comes back with a status and reasons."""
    results: list[RowResult] = []
    seen_email: dict[str, int] = {}
    seen_phone: dict[str, int] = {}

    def col(row: list[str], fld: str) -> str:
        c = mapping.get(fld)
        return row[c].strip() if c is not None and c < len(row) else ""

    for offset, row in enumerate(rows[header_index + 1:], start=header_index + 2):
        if not any(cell.strip() for cell in row):
            continue  # blank spacer rows are not candidates; counted separately
        errors: list[str] = []
        warnings: list[str] = []
        name = col(row, "name") or " ".join(p for p in (col(row, "first_name"), col(row, "last_name")) if p)
        name = re.sub(r"\s+", " ", name).strip()[:255]
        if not name:
            errors.append("Name is missing")
        email_raw = col(row, "email")
        email = normalise_email(email_raw)
        if not email_raw:
            errors.append("Email is missing")
        elif email is None:
            errors.append(f"Email '{email_raw[:80]}' is not a valid address")
        phone_raw = col(row, "phone")
        phone, phone_problem = normalise_phone(phone_raw)
        if phone_problem:
            warnings.append(f"Phone '{phone_raw[:40]}' {phone_problem}; it will be left blank")
        exp_raw = col(row, "experience")
        years, exp_problem = parse_experience(exp_raw)
        if exp_problem:
            warnings.append(f"Experience '{exp_raw[:40]}' {exp_problem}; kept as written")
        resume_ref = col(row, "resume") or None
        if "resume" in mapping:
            key = resume_key(resume_ref or "")
            if not resume_ref:
                warnings.append("No resume listed for this candidate")
            elif resume_ref.lower().startswith(("http://", "https://")):
                warnings.append("Resume is a web link; links are not downloaded. Upload the file to attach it")
            elif key not in attachment_keys:
                warnings.append(f"Resume file '{key}' was not among the uploaded files")
        values = {"name": name, "email": email or email_raw[:254], "phone": phone, "experience": exp_raw[:100] or None,
                  "experience_years": years, "college": col(row, "college")[:255] or None,
                  "location": col(row, "location")[:255] or None,
                  "current_company": col(row, "current_company")[:255] or None,
                  "notes": col(row, "notes")[:500] or None}
        status = "invalid" if errors else ("warning" if warnings else "valid")
        dup = None
        if not errors:
            if email in existing_emails:
                dup = "an existing candidate in this campaign (same email)"
            elif email in seen_email:
                dup = f"row {seen_email[email]} (same email)"
            elif phone and phone in existing_phones:
                dup = "an existing candidate in this campaign (same phone)"
            elif phone and phone in seen_phone:
                dup = f"row {seen_phone[phone]} (same phone)"
            if dup:
                status = "duplicate"
            else:
                seen_email[email] = offset
                if phone:
                    seen_phone[phone] = offset
        results.append(RowResult(offset, values, status, errors, warnings, dup, resume_ref[:500] if resume_ref else None))
    return results
