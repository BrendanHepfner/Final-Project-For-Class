"""Guess structured fields (pay, years of experience, degree, level, job type, clearance,
on-site/remote) from a posting's title and description using regular expressions.

Ported from the prototype's app/enrich.py (now only in git history). Only fills fields the source left empty.
"""
import re

SALARY_RE = re.compile(
    r"\$\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s?([kK])?"
    r"(?:\s?(?:USD|usd))?\s*(?:-|–|—|to)\s*\$?\s?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s?([kK])?"
    r"(?:\s*(?:USD|usd))?\s*(?:per|/|an|a)?\s*(hour|hr|year|yr|annum|annually)?",
)
SINGLE_HOURLY_RE = re.compile(r"\$\s?(\d+(?:\.\d+)?)\s*(?:/|per)\s*(?:hour|hr)", re.I)

YOE_RE = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?(?:years?|yrs?)(?:\s+of)?"
    r"(?:\s+\w+){0,6}?\s+(?:experience|exp\b|industry|professional|work)",
    re.I,
)
WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "ten": 10}

DEGREE_PATTERNS = [
    ("phd", r"\bph\.?\s?d\b|\bdoctorate\b|\bdoctoral\b"),
    ("master", r"\bmaster'?s\b|\bm\.s\.|\bms degree|\bmba\b|\bm\.eng"),
    ("bachelor", r"\bbachelor'?s?\b|\bb\.s\.|\bbs degree|\bb\.a\.|\bbs/ms\b|\bbs or ms\b|\bbs in\b"
                 r"|\bundergraduate degree|\bfour[- ]year degree"),
    ("associate", r"\bassociate'?s degree\b"),
]
DEGREE_RANK = {"associate": 1, "bachelor": 2, "master": 3, "phd": 4}

SENIOR_RE = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|head of|vp|vice president|"
                       r"architect|distinguished|fellow|chief|iii|iv|level 3|level 4|l5|l6|l7)\b", re.I)
ENTRY_RE = re.compile(r"\b(new grad|new graduate|university grad|graduate|entry[- ]level|junior|jr\.?|"
                      r"associate|early career|apprentice|rotational|fellowship|i|1|level 1|l1|l2)\b", re.I)
INTERN_RE = re.compile(r"\b(intern|internship|co-?op|summer 20\d\d)\b", re.I)
PART_TIME_RE = re.compile(r"\bpart[- ]time\b", re.I)
CLEARANCE_RE = re.compile(r"\b(ts/sci|top secret|secret clearance|security clearance|active secret|"
                          r"clearance required|ability to obtain (?:and maintain )?(?:a |an )?(?:us |u\.s\. )?"
                          r"(?:government )?(?:security )?clearance|dod clearance|polygraph)\b", re.I)
HYBRID_RE = re.compile(r"\bhybrid\b", re.I)
REMOTE_RE = re.compile(r"\bfully remote\b|\bremote[- ]first\b", re.I)


def _num(s, k):
    v = float(s.replace(",", ""))
    return v * 1000 if k else v


def parse_salary(text):
    """Find a yearly pay range in free text. Hourly ranges are multiplied by 2080 hours."""
    if not text:
        return None, None, None
    best = None
    for m in SALARY_RE.finditer(text):
        lo, hi = _num(m.group(1), m.group(2)), _num(m.group(3), m.group(4) or m.group(2))
        unit = (m.group(5) or "").lower()
        if unit in ("hour", "hr") or (hi < 300 and not m.group(2) and not m.group(4)):
            if hi < 300:
                lo, hi = lo * 2080, hi * 2080
            else:
                continue
        if lo < 15000 or hi > 2_000_000 or hi < lo:
            continue
        if best is None or hi > best[1]:
            best = (lo, hi, m.group(0).strip())
    if best:
        return best
    m = SINGLE_HOURLY_RE.search(text)
    if m:
        v = float(m.group(1)) * 2080
        return v, v, m.group(0)
    return None, None, None


WORD_NUM_RE = re.compile(r"\b(" + "|".join(WORD_NUMS) + r")\b(?=\s*\+?\s*(?:years?|yrs?))", re.I)


def parse_years(text):
    """Smallest "N+ years of experience" number in the text (the usual minimum)."""
    if not text or not re.search(r"years?|yrs?", text, re.I):
        return None
    text = WORD_NUM_RE.sub(lambda m: str(WORD_NUMS[m.group(1).lower()]), text)
    values = [int(m.group(1)) for m in YOE_RE.finditer(text) if 0 <= int(m.group(1)) <= 20]
    return min(values) if values else None


DEGREE_RE = re.compile("|".join(f"(?P<{level}>{pattern})" for level, pattern in DEGREE_PATTERNS))
PREFERRED_RE = re.compile(r"prefer|nice to have|bonus|plus\b|desired|ideally")


def parse_degree(text):
    """Lowest degree mentioned, and whether it reads as required (vs. preferred)."""
    if not text:
        return "", False
    low = text.lower()
    found = []
    for m in DEGREE_RE.finditer(low):
        level = m.lastgroup
        window = low[max(0, m.start() - 120): m.end() + 120]
        found.append((DEGREE_RANK[level], level, not PREFERRED_RE.search(window)))
    if not found:
        return "", False
    required = [f for f in found if f[2]]
    return min(required or found)[1], bool(required)


def infer_level(title, min_years):
    if INTERN_RE.search(title):
        return "intern"
    if SENIOR_RE.search(title):
        return "senior"
    if ENTRY_RE.search(title):
        return "entry"
    if min_years is not None:
        if min_years <= 2:
            return "entry"
        if min_years >= 5:
            return "senior"
    return "mid"


def infer_job_type(title, given):
    """Map to JobPosting.JobType values."""
    given = (given or "").lower()
    if INTERN_RE.search(title) or "intern" in given:
        return "internship"
    if "part" in given or PART_TIME_RE.search(title):
        return "part_time"
    if "contract" in given or "temporary" in given or "freelance" in given:
        return "contract"
    return "full_time"


def infer_arrangement(job):
    """Map to JobPosting.WorkArrangement values."""
    hint = (job.get("workplace") or "").lower()
    location = job.get("location") or ""
    if "hybrid" in hint or HYBRID_RE.search(location):
        return "hybrid"
    if job.get("remote") or "remote" in hint or "remote" in location.lower():
        return "remote"
    intro = (job.get("description") or "")[:3000]
    if "remote" in intro.lower() and REMOTE_RE.search(intro):
        return "remote"
    return "on_site"


def enrich(job):
    """Fill derived fields on a normalized job dict, in place. Returns the dict."""
    title = job.get("title") or ""
    desc = job.get("description") or ""

    if job.get("salary_min") is None and job.get("salary_max") is None:
        lo, hi, text = parse_salary(f"{title}\n{desc}")
        job["salary_min"], job["salary_max"] = lo, hi
        job["salary_text"] = job.get("salary_text") or text or ""

    if job.get("min_years_experience") is None:
        job["min_years_experience"] = parse_years(desc)

    degree, required = parse_degree(desc)
    if re.search(r"\bph\.?d\b", title, re.I):
        degree, required = "phd", True  # "PhD Intern", "PhD Research Scientist"
    if not degree and job.get("degree_hint"):
        degree = job["degree_hint"]
    job["degree"], job["degree_required"] = degree, required

    level = infer_level(title, job["min_years_experience"])
    hint = job.get("level_hint")
    # A new-grad list's "entry" wins over a guess, unless the title says intern or senior.
    job["experience_level"] = hint if hint and level not in ("intern", "senior") else level
    job["job_type"] = infer_job_type(title, job.get("employment_type"))
    job["work_arrangement"] = infer_arrangement(job)
    low = desc.lower()
    has_hint = any(w in low for w in ("clearance", "secret", "ts/sci", "polygraph"))
    m = CLEARANCE_RE.search(desc) if has_hint else None
    job["clearance"] = m.group(0) if m else ""
    return job
