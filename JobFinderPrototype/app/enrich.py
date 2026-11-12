"""Pull structured fields (salary, YOE, degree, level, type, clearance) out of posting text with regex."""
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
    re.I)
WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ten": 10}

DEGREE_PATTERNS = [
    ("phd", r"\bph\.?\s?d\b|\bdoctorate\b|\bdoctoral\b"),
    ("master", r"\bmaster'?s\b|\bm\.s\.|\bms degree|\bmba\b|\bm\.eng"),
    ("bachelor", r"\bbachelor'?s?\b|\bb\.s\.|\bbs degree|\bb\.a\.|\bbs/ms\b|\bbs or ms\b|\bbs in\b|\bundergraduate degree|\bfour[- ]year degree"),
    ("associate", r"\bassociate'?s degree\b"),
]
DEGREE_RANK = {"none": 0, "associate": 1, "bachelor": 2, "master": 3, "phd": 4}

SENIOR_RE = re.compile(r"\b(senior|sr\.?|staff|principal|lead|manager|director|head of|vp|vice president|"
                       r"architect|distinguished|fellow|chief|iii|iv|level 3|level 4|l5|l6|l7)\b", re.I)
ENTRY_RE = re.compile(r"\b(intern|internship|co-?op|new grad|new graduate|university grad|graduate|entry[- ]level|"
                      r"junior|jr\.?|associate|early career|apprentice|rotational|fellowship|i|1|level 1|l1|l2)\b",
                      re.I)
INTERN_RE = re.compile(r"\b(intern|internship|co-?op|summer 20\d\d)\b", re.I)
PART_TIME_RE = re.compile(r"\bpart[- ]time\b", re.I)
CLEARANCE_RE = re.compile(r"\b(ts/sci|top secret|secret clearance|security clearance|active secret|"
                          r"clearance required|ability to obtain (?:and maintain )?(?:a |an )?(?:us |u\.s\. )?"
                          r"(?:government )?(?:security )?clearance|dod clearance|polygraph)\b", re.I)


def _num(s: str, k: str | None) -> float:
    v = float(s.replace(",", ""))
    return v * 1000 if k else v


def parse_salary(text: str) -> tuple[float | None, float | None, str | None]:
    """Find an annual salary range in free text. Hourly ranges are annualized at 2080 h."""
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


def parse_yoe(text: str) -> float | None:
    if not text:
        return None
    t = text
    for w, n in WORD_NUMS.items():
        t = re.sub(rf"\b{w}\b(?=\s*\+?\s*(?:years?|yrs?))", str(n), t, flags=re.I)
    vals = []
    for m in YOE_RE.finditer(t):
        v = int(m.group(1))
        if 0 <= v <= 20:
            vals.append(v)
    # The minimum requirement is usually the smallest number quoted ("3+ years ... or 1 year with MS").
    return float(min(vals)) if vals else None


def parse_degree(text: str) -> tuple[str | None, bool]:
    """Lowest degree level mentioned, and whether it reads as required (vs preferred)."""
    if not text:
        return None, False
    low = text.lower()
    found = []
    for level, pat in DEGREE_PATTERNS:
        for m in re.finditer(pat, low):
            window = low[max(0, m.start() - 120): m.end() + 120]
            preferred = bool(re.search(r"prefer|nice to have|bonus|plus\b|desired|ideally", window))
            found.append((DEGREE_RANK[level], level, not preferred))
    if not found:
        return None, False
    required = [f for f in found if f[2]]
    pool = required or found
    lvl = min(pool)[1]
    return lvl, bool(required)


def infer_level(title: str, min_yoe: float | None) -> str:
    t = title or ""
    if INTERN_RE.search(t):
        return "intern"
    if SENIOR_RE.search(t):
        return "senior"
    if ENTRY_RE.search(t):
        return "entry"
    if min_yoe is not None:
        if min_yoe <= 2:
            return "entry"
        if min_yoe >= 5:
            return "senior"
    return "mid"


def infer_type(title: str, text: str, given: str | None) -> str:
    g = (given or "").lower()
    if INTERN_RE.search(title or "") or "intern" in g:
        return "internship"
    if "part" in g or PART_TIME_RE.search(title or ""):
        return "part-time"
    if "contract" in g or "temporary" in g:
        return "contract"
    return "full-time"


def enrich(job: dict) -> dict:
    """Fill derived fields in place (only where the source didn't supply them)."""
    desc = job.get("description") or ""
    full = f"{job.get('title','')}\n{desc}"
    if job.get("salary_min") is None and job.get("salary_max") is None:
        lo, hi, txt = parse_salary(full)
        job["salary_min"], job["salary_max"] = lo, hi
        job["salary_text"] = job.get("salary_text") or txt
    if job.get("min_yoe") is None:
        job["min_yoe"] = parse_yoe(desc)
    deg, req = parse_degree(desc)
    if re.search(r"\bph\.?d\b", job.get("title") or "", re.I):
        deg, req = "phd", True  # "PhD Intern", "PhD Research Scientist"
    elif re.search(r"\b(masters?|m\.?s\.?)\b(?! office)", job.get("title") or "", re.I) and "intern" in (job.get("title") or "").lower():
        deg, req = "master", True
    job["degree"], job["degree_required"] = deg, int(req)
    job["level"] = infer_level(job.get("title", ""), job.get("min_yoe"))
    job["employment_type"] = infer_type(job.get("title", ""), desc, job.get("employment_type"))
    m = CLEARANCE_RE.search(desc)
    job["clearance"] = m.group(0) if m else None
    loc = (job.get("location") or "").lower()
    if not job.get("remote"):
        job["remote"] = int("remote" in loc or bool(re.search(r"\bfully remote\b|\bremote[- ]first\b", desc[:3000], re.I)))
    return job
