"""Resume text extraction and parsing into a structured profile.

With an LLM configured, the LLM does the parsing. Without one, a heuristic parser fills
in what it can (contact info, skills, rough sections) and the user can edit the result
or paste JSON from their own chatbot.
"""
import re
from datetime import date
from pathlib import Path

from . import llm
from .text import find_skills

EMPTY_PROFILE = {
    "name": "", "email": "", "phone": "", "location": "", "linkedin": "", "github": "", "website": "",
    "summary": "", "skills": [], "education": [], "experience": [], "projects": [], "certifications": [],
    "total_yoe": 0,
}

PROFILE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": list(EMPTY_PROFILE.keys()),
    "properties": {
        "name": {"type": "string"}, "email": {"type": "string"}, "phone": {"type": "string"},
        "location": {"type": "string"}, "linkedin": {"type": "string"}, "github": {"type": "string"},
        "website": {"type": "string"}, "summary": {"type": "string"},
        "skills": {"type": "array", "items": {"type": "string"}},
        "education": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["school", "degree", "field", "start", "end", "gpa"],
            "properties": {k: {"type": "string"} for k in ["school", "degree", "field", "start", "end", "gpa"]}}},
        "experience": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["title", "company", "location", "start", "end", "bullets"],
            "properties": {**{k: {"type": "string"} for k in ["title", "company", "location", "start", "end"]},
                           "bullets": {"type": "array", "items": {"type": "string"}}}}},
        "projects": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "description", "tech"],
            "properties": {"name": {"type": "string"}, "description": {"type": "string"},
                           "tech": {"type": "array", "items": {"type": "string"}}}}},
        "certifications": {"type": "array", "items": {"type": "string"}},
        "total_yoe": {"type": "number"},
    },
}

PARSE_SYSTEM = (
    "You convert resumes into structured JSON. Copy text faithfully; do not invent details. "
    "Use empty strings or empty arrays for anything missing. Dates as written (e.g. 'May 2024', 'Present'). "
    "skills: a deduplicated list of concrete technical and professional skills mentioned anywhere. "
    "total_yoe: years of full-time-equivalent professional experience; count internships and co-ops "
    "as their actual duration, ignore coursework. Round to one decimal."
)


def extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n".join((p.extract_text() or "") for p in reader.pages).strip()
    if suffix == ".docx":
        import docx
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for r in t.rows:
                parts.append(" | ".join(c.text for c in r.cells))
        return "\n".join(parts).strip()
    return path.read_text(encoding="utf-8", errors="ignore").strip()


def parse(text: str) -> tuple[dict, str]:
    """Returns (profile, parsed_by)."""
    if llm.provider():
        try:
            prof = llm.complete_json(PARSE_SYSTEM, f"Resume text:\n\n{text}", PROFILE_SCHEMA, effort="low")
            return normalize(prof), llm.provider()
        except llm.LLMError:
            pass  # fall through to heuristic so upload never fails
    return heuristic_parse(text), "heuristic"


def normalize(p: dict) -> dict:
    out = dict(EMPTY_PROFILE)
    out.update({k: v for k, v in (p or {}).items() if k in EMPTY_PROFILE})
    for k in ("skills", "education", "experience", "projects", "certifications"):
        if not isinstance(out[k], list):
            out[k] = []
    try:
        out["total_yoe"] = float(out.get("total_yoe") or 0)
    except (TypeError, ValueError):
        out["total_yoe"] = 0
    return out


SECTION_RE = re.compile(
    r"^\s*(education|experience|work experience|professional experience|employment|projects|"
    r"technical projects|skills|technical skills|certifications|summary|objective|leadership|activities)\s*:?\s*$",
    re.I)
MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
DATE_RANGE_RE = re.compile(
    rf"((?:{MONTHS})[a-z]*\.?\s+\d{{4}}|\d{{1,2}}/\d{{4}}|\d{{4}})\s*[-–—to]+\s*"
    rf"((?:{MONTHS})[a-z]*\.?\s+\d{{4}}|\d{{1,2}}/\d{{4}}|\d{{4}}|present|current|now)", re.I)


def heuristic_parse(text: str) -> dict:
    p = dict(EMPTY_PROFILE)
    lines = [l.strip() for l in text.splitlines()]
    nonempty = [l for l in lines if l]
    if nonempty:
        p["name"] = nonempty[0] if len(nonempty[0]) < 60 else ""
    if m := re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text):
        p["email"] = m.group(0)
    if m := re.search(r"(\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", text):
        p["phone"] = m.group(0).strip()
    if m := re.search(r"(https?://)?(www\.)?linkedin\.com/in/[\w-]+/?", text, re.I):
        p["linkedin"] = m.group(0)
    if m := re.search(r"(https?://)?(www\.)?github\.com/[\w-]+/?", text, re.I):
        p["github"] = m.group(0)
    p["skills"] = find_skills(text)

    # Split into sections by header lines.
    sections: dict[str, list[str]] = {}
    current = "header"
    for l in lines:
        m = SECTION_RE.match(l)
        if m:
            current = m.group(1).lower()
            continue
        sections.setdefault(current, []).append(l)

    def sec(*names):
        for n in names:
            for k, v in sections.items():
                if n in k:
                    return [x for x in v if x]
        return []

    edu = sec("education")
    if edu:
        p["education"] = [{"school": edu[0], "degree": next((l for l in edu if re.search(
            r"bachelor|master|b\.?s\.?|m\.?s\.?|ph\.?d|associate|minor|major", l, re.I)), ""),
            "field": "", "start": "", "end": "", "gpa": (re.search(r"gpa[:\s]*([\d.]+)", " ".join(edu), re.I)
                                                       or [None, ""])[1]}]

    exp = sec("experience", "employment")
    jobs, cur = [], None
    for l in exp:
        is_bullet = l[:1] in "•-*▪●◦" or l.startswith("o ")
        if not is_bullet and DATE_RANGE_RE.search(l):
            if cur:
                jobs.append(cur)
            d = DATE_RANGE_RE.search(l)
            head = DATE_RANGE_RE.sub("", l).strip(" ,|–-")
            cur = {"title": head, "company": "", "location": "", "start": d.group(1), "end": d.group(2),
                   "bullets": []}
        elif cur is not None:
            if is_bullet:
                cur["bullets"].append(l.lstrip("•-*▪●◦o ").strip())
            elif not cur["company"]:
                cur["company"] = l
            elif cur["bullets"]:
                cur["bullets"][-1] += " " + l
    if cur:
        jobs.append(cur)
    p["experience"] = jobs
    p["total_yoe"] = round(sum(_duration_years(j["start"], j["end"]) for j in jobs), 1)

    proj = sec("projects")
    if proj:
        p["projects"] = [{"name": proj[0], "description": " ".join(proj[1:])[:1500], "tech": []}]
    summ = sec("summary", "objective")
    p["summary"] = " ".join(summ)[:1000]
    return p


def _to_date(s: str):
    s = (s or "").strip().lower()
    if s in ("present", "current", "now"):
        return date.today()
    if m := re.match(rf"({MONTHS})[a-z]*\.?\s+(\d{{4}})", s):
        mi = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"].index(m.group(1)[:3])
        return date(int(m.group(2)), mi + 1, 1)
    if m := re.match(r"(\d{1,2})/(\d{4})", s):
        return date(int(m.group(2)), max(1, min(12, int(m.group(1)))), 1)
    if m := re.match(r"(\d{4})", s):
        return date(int(m.group(1)), 6, 1)
    return None


def _duration_years(start: str, end: str) -> float:
    a, b = _to_date(start), _to_date(end)
    if not a or not b or b < a:
        return 0.0
    return min((b - a).days / 365.25, 15)


def profile_text(profile: dict, raw_text: str = "") -> str:
    """Flatten a profile into text for similarity scoring and LLM prompts."""
    parts = [profile.get("summary", ""), "Skills: " + ", ".join(profile.get("skills", []))]
    for e in profile.get("experience", []):
        parts.append(f"{e.get('title','')} at {e.get('company','')} ({e.get('start','')} - {e.get('end','')})")
        parts.extend(e.get("bullets", []))
    for pr in profile.get("projects", []):
        parts.append(f"Project {pr.get('name','')}: {pr.get('description','')} {' '.join(pr.get('tech', []))}")
    for ed in profile.get("education", []):
        parts.append(f"{ed.get('degree','')} {ed.get('field','')} {ed.get('school','')}")
    text = "\n".join(p for p in parts if p)
    return text if len(text) > 200 or not raw_text else raw_text
