import json
import logging
import fitz  # PyMuPDF
from pydantic import BaseModel
from app.services.llm_service import llm_gateway

logger = logging.getLogger(__name__)


class ParsedResume(BaseModel):
    name: str
    email: str = ""
    phone: str = ""
    skills: list[str] = []
    experience: list[dict] = []
    education: list[dict] = []
    summary: str = ""
    years_of_experience: int = 0


RESUME_PARSE_PROMPT = """Extract structured information from this resume text. Return valid JSON with these fields:
- name: candidate's full name
- email: email address (empty string if not found)
- phone: phone number (empty string if not found)
- skills: list of technical skills mentioned
- experience: list of objects with {title, company, duration, description}
- education: list of objects with {degree, institution, year}
- summary: 2-sentence professional summary
- years_of_experience: estimated total years of professional experience (integer)

Resume text:
{resume_text}"""


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    text = ""
    for page in doc:
        text += page.get_text()
    doc.close()
    return text.strip()


async def parse_resume(pdf_bytes: bytes) -> ParsedResume:
    text = extract_text_from_pdf(pdf_bytes)
    if not text:
        raise ValueError("Could not extract text from PDF")

    try:
        result, _ = await llm_gateway.call_structured(
            messages=[
                {"role": "system", "content": "You are a resume parser. Extract structured data accurately. Return valid JSON only."},
                {"role": "user", "content": RESUME_PARSE_PROMPT.format(resume_text=text[:4000])},
            ],
            schema=ParsedResume,
            temperature=0.1,
        )
        return result
    except Exception as e:
        logger.warning(f"LLM resume parse failed: {e}, falling back to basic extraction")
        return _basic_parse(text)


def _basic_parse(text: str) -> ParsedResume:
    import re
    lines = text.strip().split("\n")
    name = lines[0].strip() if lines else "Unknown"
    email_match = re.search(r'[\w.+-]+@[\w-]+\.[\w.]+', text)
    email = email_match.group(0) if email_match else ""
    return ParsedResume(name=name, email=email, summary=text[:200])


async def parse_resume_text(text: str) -> ParsedResume:
    try:
        result, _ = await llm_gateway.call_structured(
            messages=[
                {"role": "system", "content": "You are a resume parser. Extract structured data accurately. Return valid JSON only."},
                {"role": "user", "content": RESUME_PARSE_PROMPT.format(resume_text=text[:4000])},
            ],
            schema=ParsedResume,
            temperature=0.1,
        )
        return result
    except Exception as e:
        logger.warning(f"LLM resume parse failed: {e}")
        return _basic_parse(text)
