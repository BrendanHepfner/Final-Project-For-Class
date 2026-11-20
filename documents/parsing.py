"""Resume text extraction and parsing into a structured profile (ported from the prototype,
app/resume.py).

The parser fills in what it can find (contact info, skills, education, experience with
dates, projects) and the user can correct it on the resume page.

match_fields() turns a parsed resume into the same kind of columns JobPosting has
(skills, years of experience, degree, term index), so the two can be compared directly.
"""
import re
from datetime import date

from jobfinder.matching.text import encode_terms, find_skills, stems
from jobfinder.scraper.enrich import DEGREE_RANK, DEGREE_RE

PARSER_VERSION = "1.0"

EMPTY_PROFILE = {
    "name": "", "email": "", "phone": "", "location": "", "linkedin": "", "github": "", "website": "",
    "summary": "", "skills": [], "education": [], "experience": [], "projects": [], "certifications": [],
    "total_yoe": 0,
    # Lowercase skills the user said they don't have (by clicking a matched skill in search).
    # They're left out of match scores even when the resume text mentions them.
    "skills_removed": [],
}

ALLOWED_EXTENSIONS = (".pdf", ".docx", ".txt", ".md")


class UnreadableResume(Exception):
    pass


def extract_text(file, filename):
    """Plain text of an uploaded resume (PDF, DOCX, TXT/MD). `file` is a file-like object."""
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    try:
        if suffix == ".pdf":
            import pdfplumber

            with pdfplumber.open(file) as pdf:
                return "\n".join((page.extract_text() or "") for page in pdf.pages).strip()
        if suffix == ".docx":
            import docx

            d = docx.Document(file)
            parts = [p.text for p in d.paragraphs]
            for t in d.tables:
                for r in t.rows:
                    parts.append(" | ".join(c.text for c in r.cells))
            return "\n".join(parts).strip()
        return file.read().decode("utf-8", errors="ignore").strip()
    except Exception as e:  # corrupt or password-protected files
        raise UnreadableResume(f"Couldn't read that file ({e.__class__.__name__}).") from e


def parse(text):
    """The parsed profile (shape: EMPTY_PROFILE) for a resume's text."""
    return normalize(heuristic_parse(text))


def normalize(p):
    out = dict(EMPTY_PROFILE)
    out.update({k: v for k, v in (p or {}).items() if k in EMPTY_PROFILE})
    for k in ("skills", "education", "experience", "projects", "certifications", "skills_removed"):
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


def heuristic_parse(text):
    p = dict(EMPTY_PROFILE)
    lines = [line.strip() for line in text.splitlines()]
    nonempty = [line for line in lines if line]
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
    sections = {}
    current = "header"
    for line in lines:
        m = SECTION_RE.match(line)
        if m:
            current = m.group(1).lower()
            continue
        sections.setdefault(current, []).append(line)

    def sec(*names):
        for n in names:
            for k, v in sections.items():
                if n in k:
                    return [x for x in v if x]
        return []

    edu = sec("education")
    if edu:
        p["education"] = [{"school": edu[0], "degree": next((line for line in edu if re.search(
            r"bachelor|master|b\.?s\.?|m\.?s\.?|ph\.?d|associate|minor|major", line, re.I)), ""),
            "field": "", "start": "", "end": "", "gpa": (re.search(r"gpa[:\s]*([\d.]+)", " ".join(edu), re.I)
                                                       or [None, ""])[1]}]

    exp = sec("experience", "employment")
    jobs, cur = [], None
    for line in exp:
        is_bullet = line[:1] in "•-*▪●◦" or line.startswith("o ")
        if not is_bullet and DATE_RANGE_RE.search(line):
            if cur:
                jobs.append(cur)
            d = DATE_RANGE_RE.search(line)
            head = DATE_RANGE_RE.sub("", line).strip(" ,|–-")
            cur = {"title": head, "company": "", "location": "", "start": d.group(1), "end": d.group(2),
                   "bullets": []}
        elif cur is not None:
            if is_bullet:
                cur["bullets"].append(line.lstrip("•-*▪●◦o ").strip())
            elif not cur["company"]:
                cur["company"] = line
            elif cur["bullets"]:
                cur["bullets"][-1] += " " + line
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


def _to_date(s):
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


def _duration_years(start, end):
    a, b = _to_date(start), _to_date(end)
    if not a or not b or b < a:
        return 0.0
    return min((b - a).days / 365.25, 15)


def profile_text(profile, raw_text=""):
    """Flatten a profile into text for similarity scoring."""
    parts = [profile.get("summary", ""), "Skills: " + ", ".join(profile.get("skills", []))]
    for e in profile.get("experience", []):
        parts.append(f"{e.get('title', '')} at {e.get('company', '')} ({e.get('start', '')} - {e.get('end', '')})")
        parts.extend(e.get("bullets", []))
    for pr in profile.get("projects", []):
        parts.append(f"Project {pr.get('name', '')}: {pr.get('description', '')} {' '.join(pr.get('tech', []))}")
    for ed in profile.get("education", []):
        parts.append(f"{ed.get('degree', '')} {ed.get('field', '')} {ed.get('school', '')}")
    text = "\n".join(p for p in parts if p)
    return text if len(text) > 200 or not raw_text else raw_text


# ---------------------------------------------------------------- comparable columns

def highest_degree(profile, raw_text=""):
    """Highest degree on the resume, as a JobPosting.Degree value ("" if none found)."""
    text = " ".join(f"{e.get('degree', '')} {e.get('field', '')}" for e in profile.get("education", []))
    found = [m.lastgroup for m in DEGREE_RE.finditer((text or raw_text).lower())]
    return max(found, key=DEGREE_RANK.get) if found else ""


def match_fields(profile, raw_text):
    """Resume columns that mirror JobPosting's (see Resume in documents/models.py)."""
    skills = {s.lower().strip() for s in profile.get("skills", []) if s and s.strip()}
    skills |= set(find_skills(raw_text))
    skills -= set(profile.get("skills_removed") or [])
    text = profile_text(profile, raw_text)
    return {
        "skills": sorted(skills),
        "total_yoe": float(profile.get("total_yoe") or 0),
        "degree": highest_degree(profile, raw_text),
        "match_terms": encode_terms(stems(text), len(text)),
    }
