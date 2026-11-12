"""Search pipeline: gather -> filter -> score -> (LLM rerank) -> top N."""
import asyncio
import json
import re

from . import db, llm, sources
from .config import MAX_DETAIL_FETCHES
from .enrich import DEGREE_RANK
from .resume import profile_text
from .text import TfIdf, find_skills, phrase_in, split_phrases, stem, stems, tokens

TITLE_SYNONYMS = {
    "intern": ["internship", "co-op", "coop"],
    "internship": ["intern", "co-op"],
    "swe": ["software engineer", "software developer"],
    "sde": ["software development engineer", "software engineer"],
    "software engineer": ["software developer", "software development engineer"],
    "ml engineer": ["machine learning engineer"],
    "machine learning engineer": ["ml engineer"],
    "sales development representative": ["sdr", "business development representative", "bdr"],
    "sdr": ["sales development representative", "business development representative", "bdr"],
    "account executive": ["ae"],
    "new grad": ["new graduate", "university graduate", "early career", "entry level"],
}

US_STATES = {
    "AL": "alabama", "AK": "alaska", "AZ": "arizona", "AR": "arkansas", "CA": "california", "CO": "colorado",
    "CT": "connecticut", "DE": "delaware", "FL": "florida", "GA": "georgia", "HI": "hawaii", "ID": "idaho",
    "IL": "illinois", "IN": "indiana", "IA": "iowa", "KS": "kansas", "KY": "kentucky", "LA": "louisiana",
    "ME": "maine", "MD": "maryland", "MA": "massachusetts", "MI": "michigan", "MN": "minnesota",
    "MS": "mississippi", "MO": "missouri", "MT": "montana", "NE": "nebraska", "NV": "nevada",
    "NH": "new hampshire", "NJ": "new jersey", "NM": "new mexico", "NY": "new york", "NC": "north carolina",
    "ND": "north dakota", "OH": "ohio", "OK": "oklahoma", "OR": "oregon", "PA": "pennsylvania",
    "RI": "rhode island", "SC": "south carolina", "SD": "south dakota", "TN": "tennessee", "TX": "texas",
    "UT": "utah", "VT": "vermont", "VA": "virginia", "WA": "washington", "WV": "west virginia",
    "WI": "wisconsin", "WY": "wyoming", "DC": "district of columbia",
}
METROS = {
    "bay area": ["san francisco", "san jose", "palo alto", "mountain view", "sunnyvale", "oakland", "menlo park",
                 "redwood city", "santa clara", "foster city", "hayward", "fremont", "san mateo", "bay area"],
    "sf": ["san francisco"], "nyc": ["new york"], "la": ["los angeles", "el segundo", "long beach", "hawthorne",
                                                         "irvine", "costa mesa", "torrance", "santa monica"],
    "los angeles": ["los angeles", "el segundo", "long beach", "hawthorne", "costa mesa", "torrance", "santa monica"],
    "dc": ["washington, dc", "washington dc", "arlington", "reston", "mclean", "herndon", "alexandria",
           "chantilly", "dulles", "bethesda", "columbia, md", "fairfax", "washington d.c."],
    "seattle": ["seattle", "bellevue", "redmond", "kirkland", "everett"],
    "boston": ["boston", "cambridge", "somerville", "waltham", "burlington, ma"],
    "austin": ["austin"], "denver": ["denver", "boulder", "colorado springs", "centennial", "aurora, co"],
}
US_WORDS = re.compile(r"\b(united states|usa|u\.s\.|us)\b", re.I)
STATE_ABBR_RE = re.compile(r",\s*(" + "|".join(US_STATES) + r")\b")


def _norm_params(p: dict) -> dict:
    out = dict(p)
    out["title_phrases"] = split_phrases(p.get("title_keywords"))
    out["desc_phrases"] = split_phrases(p.get("description_keywords"))
    out["locations"] = split_phrases(p.get("locations"))
    inds = p.get("industries") or []
    out["industries"] = [i.lower() for i in (split_phrases(inds) if isinstance(inds, str) else inds)]
    out["employment_types"] = [t.lower() for t in (p.get("employment_types") or [])]
    out["limit"] = max(1, min(200, int(p.get("limit") or 20)))
    for k in ("min_salary", "max_yoe"):
        try:
            out[k] = float(p[k]) if p.get(k) not in (None, "") else None
        except (TypeError, ValueError):
            out[k] = None
    out["degree"] = (p.get("degree") or "").lower() or None
    out["entry_level"] = bool(p.get("entry_level"))
    return out


# ---------------------------------------------------------------- matching helpers

def title_match(title: str, phrases: list[str]) -> float:
    t_low = (title or "").lower()
    t_stems = set(stems(title))
    best = 0.0
    for ph in phrases:
        for variant in [ph] + TITLE_SYNONYMS.get(ph.lower(), []):
            s = phrase_in(variant, t_stems, t_low)
            # Require every word of the phrase; verbatim phrases score a bit higher.
            if s >= 1.0:
                verbatim = re.search(r"(?<![a-z0-9])" + re.escape(variant.lower()) + r"(?![a-z0-9])", t_low)
                best = max(best, 1.0 if verbatim else 0.85)
    return best


FOREIGN_RE = re.compile(
    r"\b(canada|toronto|vancouver|montreal|united kingdom|uk|england|london|ireland|dublin|germany|berlin|munich|"
    r"switzerland|zurich|france|paris|netherlands|amsterdam|spain|madrid|barcelona|poland|warsaw|india|bangalore|"
    r"bengaluru|hyderabad|israel|tel aviv|japan|tokyo|singapore|australia|sydney|melbourne|korea|seoul|taiwan|"
    r"china|mexico|brazil|emea|europe|apac|latam|philippines|ukraine|romania|sweden|denmark|norway|finland)\b", re.I)


def _foreign_only(job_loc: str) -> bool:
    """True if the location names only non-US places (so 'Remote - Zurich' doesn't count as US remote)."""
    return bool(FOREIGN_RE.search(job_loc)) and not (
        US_WORDS.search(job_loc) or STATE_ABBR_RE.search(job_loc) or
        any(name in job_loc.lower() for name in US_STATES.values()))


def location_match(job_loc: str, remote: int, wanted: list[str]) -> bool | None:
    """True/False, or None if the posting has no location to compare."""
    if not wanted:
        return True
    jl = (job_loc or "").lower()
    if not jl and not remote:
        return None
    for w in wanted:
        wl = w.lower().strip()
        if wl in ("remote", "anywhere"):
            if (remote or "remote" in jl) and not _foreign_only(job_loc or ""):
                return True
            continue
        if wl in ("us", "usa", "united states", "u.s."):
            if US_WORDS.search(jl) or STATE_ABBR_RE.search(job_loc or "") or \
                    any(name in jl for name in US_STATES.values()):
                return True
            continue
        if wl in METROS:
            if any(c in jl for c in METROS[wl]):
                return True
            continue
        parts = [x.strip() for x in w.split(",") if x.strip()]
        if len(parts) == 1 and (parts[0].upper() in US_STATES or parts[0].lower() in US_STATES.values()):
            abbr = parts[0].upper() if parts[0].upper() in US_STATES else \
                next(k for k, v in US_STATES.items() if v == parts[0].lower())
            if re.search(rf"(,\s*|\b){abbr}\b", job_loc or "") or US_STATES[abbr] in jl:
                return True
            continue
        city = parts[0].lower()
        if re.search(rf"\b{re.escape(city)}\b", jl):
            return True
    return False


# ---------------------------------------------------------------- pipeline

def _prefilter_sql(phrases: list[str]) -> tuple[str, list]:
    clauses, params = [], []
    for ph in phrases:
        for variant in [ph] + TITLE_SYNONYMS.get(ph.lower(), []):
            toks = [stem(t) for t in tokens(variant)] or [variant.lower()]
            clauses.append("(" + " AND ".join("lower(title) LIKE ?" for _ in toks) + ")")
            params.extend(f"%{t}%" for t in toks)
    return " OR ".join(clauses) or "1=1", params


def _dedupe(jobs: list[dict]) -> list[dict]:
    best: dict[str, dict] = {}
    for j in jobs:
        key = re.sub(r"\W+", " ", f"{j['company']}|{j['title']}|{(j['location'] or '')[:30]}".lower()).strip()
        cur = best.get(key)
        rank = (j.get("has_details") or 0, j.get("salary_max") is not None, j["source"] in sources.BOARDS)
        if not cur or rank > cur["_rank"]:
            j["_rank"] = rank
            best[key] = j
    return list(best.values())


def _hard_filter(j: dict, p: dict, flags: list[str]) -> bool:
    """Return False to drop the job. Unknown values are kept and flagged."""
    loc_ok = location_match(j.get("location"), j.get("remote") or 0, p["locations"])
    if loc_ok is False:
        return False
    if loc_ok is None:
        flags.append("location not listed")

    et = (j.get("employment_type") or "full-time").lower()
    if p["employment_types"] and et not in p["employment_types"]:
        return False

    if p["entry_level"]:
        lvl = j.get("level")
        if lvl == "senior":
            return False
        if lvl == "mid":
            if j.get("min_yoe") is not None and j["min_yoe"] > 2:
                return False
            if j.get("min_yoe") is None:
                flags.append("level unclear")

    if j.get("has_details"):
        if p["max_yoe"] is not None:
            if j.get("min_yoe") is None:
                flags.append("YOE not listed")
            elif j["min_yoe"] > p["max_yoe"]:
                return False
        if p["min_salary"] is not None:
            if j.get("salary_max") is None and j.get("salary_min") is None:
                flags.append("salary not listed")
            elif (j.get("salary_max") or j.get("salary_min")) < p["min_salary"]:
                return False
        if p["degree"] and p["degree"] in DEGREE_RANK and j.get("degree_required") and j.get("degree"):
            if DEGREE_RANK.get(j["degree"], 0) > DEGREE_RANK[p["degree"]]:
                return False
    else:
        flags.append("details unavailable")

    if p["industries"]:
        ind = (j.get("industry") or "").lower()
        if not ind:
            flags.append("industry unknown")
        elif not any(w in ind or ind in w for w in p["industries"]):
            return False
    return True


async def run_search(params: dict, resume_id: int | None = None, use_llm: bool = True,
                     progress=None) -> dict:
    p = _norm_params(params)
    if not p["title_phrases"]:
        raise ValueError("Job title keywords are required.")

    def step(msg):
        if progress:
            progress(msg)

    step("Refreshing company job boards")
    await sources.refresh_boards()
    step("Querying job aggregators")
    agg_status = await sources.fetch_aggregators(p["title_phrases"], p["locations"])

    step("Filtering postings")
    matched = await asyncio.to_thread(_title_and_location_matches, p)

    # Fetch Greenhouse descriptions for the most promising matches.
    need = sum(1 for j in matched if not j.get("has_details"))
    step(f"Fetching details for {min(need, MAX_DETAIL_FETCHES)} postings")
    await sources.fill_greenhouse_details(matched)

    step("Scoring postings")
    resume = db.get_resume(resume_id) if resume_id else None
    kept = await asyncio.to_thread(_filter_and_score, matched, p, resume)

    llm_used = None
    if resume and use_llm and llm.provider() and kept:
        step("Asking the LLM to rate resume fit")
        llm_used = await _llm_rerank(kept, resume)

    s = db.get_settings()
    wr, wk, ws = (float(s.get("weight_resume", 0.6)), float(s.get("weight_keyword", 0.3)),
                  float(s.get("weight_salary", 0.1)))
    if not resume:
        wk, ws, wr = wk + wr * 0.75, ws + wr * 0.25, 0.0
    total = (wr + wk + ws) or 1
    for j in kept:
        j["score"] = (wr * j["resume_score"] + wk * j["keyword_score"] + ws * j["salary_score"]) / total
        if p["entry_level"]:  # explicit new-grad/intern roles beat ones whose level we couldn't tell
            j["score"] += 8 if j.get("level") in ("entry", "intern") else -5 if "level unclear" in j["flags"] else 0
        j["score"] = round(max(0, min(100, j["score"])), 1)
        flag_salary = "salary not listed"
        if j.get("salary_max") is None and j.get("salary_min") is None and flag_salary not in j["flags"]:
            j["flags"].append(flag_salary)
        if j.get("clearance"):
            j["flags"].append(f"clearance: {j['clearance']}")
    kept.sort(key=lambda j: j["score"], reverse=True)
    top = kept[: p["limit"]]

    apps = {a["job_id"]: a for a in db.rows("SELECT * FROM applications")}
    results = [_public(j, apps.get(j["id"])) for j in top]
    return {"results": results, "total_matched": len(kept), "sources": agg_status, "llm": llm_used,
            "all_ids": [j["id"] for j in kept],
            "candidates": len(matched)}


def _title_and_location_matches(p: dict) -> list[dict]:
    where, args = _prefilter_sql(p["title_phrases"])
    cands = db.rows(f"SELECT * FROM jobs WHERE {where}", args)
    industries = sources.company_industry()
    matched = []
    for j in cands:
        tm = title_match(j["title"], p["title_phrases"])
        if tm <= 0:
            continue
        j["_title"] = tm
        j["industry"] = j.get("industry") or industries.get((j.get("company") or "").lower())
        if location_match(j.get("location"), j.get("remote") or 0, p["locations"]) is False:
            continue
        matched.append(j)
    matched = _dedupe(matched)
    matched.sort(key=lambda j: (j["_title"], j.get("posted_at") or ""), reverse=True)
    return matched


def _filter_and_score(matched: list[dict], p: dict, resume: dict | None) -> list[dict]:
    kept = []
    for j in matched:
        flags: list[str] = []
        if _hard_filter(j, p, flags):
            j["flags"] = flags
            kept.append(j)
    _score(kept, p, resume)
    return kept


def _score(jobs: list[dict], p: dict, resume: dict | None):
    # Keyword relevance: title match strength + description keyword coverage.
    for j in jobs:
        desc = j.get("description") or ""
        d_low, d_stems = desc.lower(), set(stems(desc))
        title_part = j["_title"]
        if p["desc_phrases"]:
            hits = [phrase_in(ph, d_stems, d_low) for ph in p["desc_phrases"]]
            j["keyword_hits"] = [ph for ph, h in zip(p["desc_phrases"], hits) if h >= 1.0]
            desc_part = sum(hits) / len(hits)
            j["keyword_score"] = round(100 * (0.4 * title_part + 0.6 * desc_part), 1)
        else:
            j["keyword_hits"] = []
            j["keyword_score"] = round(100 * title_part, 1)

    # Salary: percentile of salary midpoint among postings that list one; unknown gets a neutral-low score.
    mids = sorted(((j.get("salary_min") or j["salary_max"]) + (j.get("salary_max") or j["salary_min"])) / 2
                  for j in jobs if j.get("salary_max") or j.get("salary_min"))
    for j in jobs:
        if j.get("salary_max") or j.get("salary_min"):
            mid = ((j.get("salary_min") or j["salary_max"]) + (j.get("salary_max") or j["salary_min"])) / 2
            rank = sum(1 for m in mids if m <= mid)
            j["salary_score"] = round(100 * rank / len(mids), 1)
        else:
            j["salary_score"] = 35.0

    # Resume relevance (local): TF-IDF cosine + skill overlap, with a penalty for big YOE gaps.
    if not resume:
        for j in jobs:
            j["resume_score"] = 0.0
        return
    prof = resume.get("profile") or {}
    rtext = profile_text(prof, resume.get("raw_text") or "")
    rskills = set(s.lower() for s in prof.get("skills", [])) | set(find_skills(resume.get("raw_text") or ""))
    for have, implies in SKILL_IMPLIES.items():
        if have in rskills:
            rskills |= implies
    docs = [stems(f"{j['title']} {j.get('description') or ''}") for j in jobs]
    rdoc = stems(rtext)
    tf = TfIdf(docs + [rdoc])
    rvec = tf.vec(rdoc)
    cos = [tf.cosine(rvec, tf.vec(d)) for d in docs]
    maxc = max(cos) if cos else 1
    ryoe = float(prof.get("total_yoe") or 0)
    for j, c in zip(jobs, cos):
        jskills = set(find_skills(f"{j['title']} {j.get('description') or ''}"))
        overlap = len(jskills & rskills) / len(jskills) if jskills else 0.3
        score = 60 * (c / maxc if maxc else 0) + 40 * overlap
        if j.get("min_yoe") is not None and j["min_yoe"] > ryoe + 1:
            score -= min(25, 5 * (j["min_yoe"] - ryoe))
        if not j.get("has_details") or len(j.get("description") or "") < 200:
            score = min(score, 45)  # title-only postings can't demonstrate a strong fit
        j["resume_score"] = round(max(0, min(100, score)), 1)
        j["skills_matched"] = sorted(jskills & rskills)
        j["skills_missing"] = sorted(jskills - rskills)[:10]
        j["fit_source"] = "local"


SKILL_IMPLIES = {
    "ros2": {"ros", "robotics"}, "pytorch": {"machine learning", "deep learning"},
    "tensorflow": {"machine learning", "deep learning"}, "opencv": {"computer vision"},
    "slam": {"localization", "perception"}, "golang": {"go"}, "postgresql": {"sql"}, "mysql": {"sql"},
    "kubernetes": {"docker"}, "next.js": {"react", "javascript"}, "typescript": {"javascript"},
}

FIT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["results"],
    "properties": {"results": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["job_id", "score", "summary", "matched", "missing"],
        "properties": {
            "job_id": {"type": "string"}, "score": {"type": "number"}, "summary": {"type": "string"},
            "matched": {"type": "array", "items": {"type": "string"}},
            "missing": {"type": "array", "items": {"type": "string"}},
        }}}},
}
FIT_SYSTEM = (
    "You are a candid technical recruiter. For each job, rate how well this candidate meets the job's "
    "requirements on a 0-100 scale: 90+ = meets essentially all required and most preferred qualifications; "
    "70 = meets most required; 50 = meets some, notable gaps; below 30 = poor fit. Weigh hard requirements "
    "(years of experience, degree, must-have skills, clearances) more than nice-to-haves. Be specific. "
    "summary: one or two sentences addressed to the candidate. matched/missing: short phrases (max 5 each)."
)


async def _llm_rerank(jobs: list[dict], resume: dict) -> str | None:
    s = db.get_settings()
    k = int(s.get("llm_rank_top_k") or 30)
    prov = llm.provider()
    # Pre-rank with local scores so the LLM only sees the strongest candidates.
    jobs.sort(key=lambda j: 0.65 * j["resume_score"] + 0.35 * j["keyword_score"], reverse=True)
    top = jobs[:k]
    cached = {r["job_id"]: r for r in db.rows(
        f"SELECT * FROM fit_cache WHERE resume_id = ? AND provider = ? AND job_id IN ({','.join('?' * len(top))})",
        [resume["id"], prov, *[j["id"] for j in top]])} if top else {}
    todo = [j for j in top if j["id"] not in cached]

    prof = resume.get("profile") or {}
    candidate = json.dumps({k2: prof.get(k2) for k2 in
                            ("summary", "skills", "education", "experience", "projects", "certifications", "total_yoe")},
                           ensure_ascii=False)
    batches = [todo[i:i + 5] for i in range(0, len(todo), 5)]
    sem = asyncio.Semaphore(4)
    errors = []

    async def one(batch):
        listing = "\n\n".join(
            f"<job id=\"{j['id']}\">\nTitle: {j['title']}\nCompany: {j['company']}\nLocation: {j['location']}\n"
            f"{(j.get('description') or '(no description available)')[:7000]}\n</job>" for j in batch)
        user = f"<candidate>\n{candidate}\n</candidate>\n\n{listing}\n\nReturn one result per job id."
        async with sem:
            try:
                out = await asyncio.to_thread(llm.complete_json, FIT_SYSTEM, user, FIT_SCHEMA, 8000, "low")
            except llm.LLMError as e:
                errors.append(str(e))
                return
        for r in out.get("results", []):
            if any(r["job_id"] == j["id"] for j in batch):
                db.execute("INSERT OR REPLACE INTO fit_cache VALUES (?,?,?,?,?,?,?,?)",
                           (resume["id"], r["job_id"], prov, max(0, min(100, r["score"])), r["summary"],
                            json.dumps(r["matched"]), json.dumps(r["missing"]), db.now()))
                cached[r["job_id"]] = {"score": r["score"], "summary": r["summary"],
                                       "matched": json.dumps(r["matched"]), "missing": json.dumps(r["missing"])}

    await asyncio.gather(*(one(b) for b in batches))
    for j in jobs:
        c = cached.get(j["id"])
        if c:
            j["resume_score"] = round(float(c["score"]), 1)
            j["fit_summary"] = c["summary"]
            j["skills_matched"] = json.loads(c["matched"])
            j["skills_missing"] = json.loads(c["missing"])
            j["fit_source"] = prov
        else:
            j["resume_score"] = round(j["resume_score"] * 0.8, 1)  # unrated tail stays below rated jobs
    if errors and not any(j.get("fit_source") == prov for j in jobs):
        return f"LLM unavailable: {errors[0]}"
    return prov


def _public(j: dict, app: dict | None) -> dict:
    keys = ["id", "source", "company", "title", "location", "remote", "url", "posted_at", "salary_min",
            "salary_max", "salary_text", "employment_type", "min_yoe", "degree", "degree_required", "level",
            "industry", "clearance", "score", "resume_score", "keyword_score", "salary_score", "flags",
            "keyword_hits", "skills_matched", "skills_missing", "fit_summary", "fit_source"]
    out = {k: j.get(k) for k in keys}
    out["snippet"] = (j.get("description") or "")[:600]
    out["application_status"] = app["status"] if app else None
    return out
