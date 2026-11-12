"""Job sources. All are public APIs or official job-board feeds; no scraping of sites that forbid it.

- Company boards (no key): Greenhouse, Lever, Ashby. Companies listed in companies.json.
- Aggregators (optional keys from Settings): Adzuna, USAJobs, JSearch (Google for Jobs), Remotive (no key).
"""
import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone

import httpx

from . import db
from .config import BOARD_CACHE_HOURS, COMPANIES_FILE, MAX_DETAIL_FETCHES, USER_AGENT
from .enrich import enrich
from .text import strip_html

log = logging.getLogger("jobfinder.sources")
HEADERS = {"User-Agent": USER_AGENT, "Accept": "application/json"}


def companies() -> list[dict]:
    return json.loads(COMPANIES_FILE.read_text(encoding="utf-8"))


def company_industry() -> dict[str, str]:
    return {c["name"].lower(): c["industry"] for c in companies()}


def _iso_ms(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- company boards

def _greenhouse_list(c, data) -> list[dict]:
    out = []
    for j in data.get("jobs", []):
        out.append({
            "id": f"greenhouse:{c['slug']}:{j['id']}", "source": "greenhouse", "company": c["name"],
            "title": j.get("title", ""), "location": (j.get("location") or {}).get("name", ""),
            "url": j.get("absolute_url"), "posted_at": j.get("first_published") or j.get("updated_at"),
            "description": "", "has_details": 0, "industry": c["industry"],
        })
    return out


def _lever_list(c, data) -> list[dict]:
    out = []
    for j in data if isinstance(data, list) else []:
        cats = j.get("categories") or {}
        desc = j.get("descriptionPlain") or strip_html(j.get("description", ""))
        for li in j.get("lists") or []:
            desc += f"\n\n{li.get('text','')}\n{strip_html(li.get('content',''))}"
        desc += "\n\n" + (j.get("additionalPlain") or "")
        sr = j.get("salaryRange") or {}
        smin, smax = sr.get("min"), sr.get("max")
        if smin and sr.get("interval", "").startswith("per-hour"):
            smin, smax = smin * 2080, (smax or smin) * 2080
        locs = cats.get("allLocations") or [cats.get("location", "")]
        out.append({
            "id": f"lever:{c['slug']}:{j['id']}", "source": "lever", "company": c["name"],
            "title": j.get("text", ""), "location": "; ".join(l for l in locs if l),
            "remote": int(j.get("workplaceType") == "remote"),
            "url": j.get("hostedUrl") or j.get("applyUrl"), "posted_at": _iso_ms(j.get("createdAt")),
            "description": desc.strip(), "salary_min": smin, "salary_max": smax,
            "salary_text": f"${smin:,.0f} - ${smax:,.0f}" if smin and smax else None,
            "employment_type": cats.get("commitment"), "has_details": 1, "industry": c["industry"],
        })
    return out


def _ashby_list(c, data) -> list[dict]:
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        smin = smax = None
        comp = j.get("compensation") or {}
        for sc in comp.get("summaryComponents") or []:
            if sc.get("compensationType") == "Salary":
                smin, smax = sc.get("minValue"), sc.get("maxValue")
                if smin and "HOUR" in (sc.get("interval") or "").upper():
                    smin, smax = smin * 2080, (smax or smin) * 2080
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        out.append({
            "id": f"ashby:{c['slug']}:{j['id']}", "source": "ashby", "company": c["name"],
            "title": j.get("title", ""), "location": "; ".join(l for l in locs if l),
            "remote": int(bool(j.get("isRemote")) or j.get("workplaceType") == "Remote"),
            "url": j.get("jobUrl") or j.get("applyUrl"), "posted_at": j.get("publishedAt"),
            "description": j.get("descriptionPlain") or strip_html(j.get("descriptionHtml", "")),
            "salary_min": smin, "salary_max": smax,
            "salary_text": comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary"),
            "employment_type": j.get("employmentType"), "has_details": 1, "industry": c["industry"],
        })
    return out


BOARDS = {
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", _greenhouse_list),
    "lever": ("https://api.lever.co/v0/postings/{slug}?mode=json", _lever_list),
    "ashby": ("https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", _ashby_list),
}


async def _fetch_board(client: httpx.AsyncClient, c: dict, sem: asyncio.Semaphore):
    key = f"{c['ats']}:{c['slug']}"
    url_t, parser = BOARDS[c["ats"]]
    async with sem:
        try:
            r = await client.get(url_t.format(slug=c["slug"]), timeout=45)
            r.raise_for_status()
            jobs = parser(c, r.json())
        except Exception as e:  # one bad board shouldn't break a search
            log.warning("board %s failed: %s", key, e)
            db.execute("INSERT OR REPLACE INTO board_cache(board, fetched_at, job_count, error) VALUES (?,?,?,?)",
                       (key, db.now(), 0, str(e)[:300]))
            return
    await asyncio.to_thread(_store_board, c, key, jobs)


def _store_board(c: dict, key: str, jobs: list[dict]):
    stamp = db.now()
    for j in jobs:
        j["fetched_at"] = stamp
        if j["has_details"]:
            enrich(j)
    db.upsert_jobs(jobs)
    # Remove postings that disappeared from the board (filled or closed).
    db.execute("DELETE FROM jobs WHERE source = ? AND company = ? AND fetched_at < ?", (c["ats"], c["name"], stamp))
    db.execute("INSERT OR REPLACE INTO board_cache(board, fetched_at, job_count, error) VALUES (?,?,?,NULL)",
               (key, stamp, len(jobs)))


async def refresh_boards(force: bool = False):
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=BOARD_CACHE_HOURS)).isoformat(timespec="seconds")
    fresh = {r["board"] for r in db.rows("SELECT board FROM board_cache WHERE fetched_at > ? AND error IS NULL",
                                         (cutoff,))}
    todo = [c for c in companies() if force or f"{c['ats']}:{c['slug']}" not in fresh]
    if not todo:
        return 0
    sem = asyncio.Semaphore(12)
    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True) as client:
        await asyncio.gather(*(_fetch_board(client, c, sem) for c in todo))
    return len(todo)


async def fill_greenhouse_details(jobs: list[dict]) -> list[dict]:
    """Greenhouse list endpoints omit descriptions; fetch details only for candidate matches."""
    need = [j for j in jobs if j["source"] == "greenhouse" and not j.get("has_details")][:MAX_DETAIL_FETCHES]
    if not need:
        return jobs
    sem = asyncio.Semaphore(16)

    async def one(client, j):
        _, slug, jid = j["id"].split(":", 2)
        async with sem:
            try:
                r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}",
                                     params={"pay_transparency": "true"}, timeout=30)
                r.raise_for_status()
                d = r.json()
            except Exception as e:
                log.warning("greenhouse detail %s failed: %s", j["id"], e)
                return
        j["description"] = strip_html(d.get("content", ""))
        for pr in d.get("pay_input_ranges") or []:
            lo, hi = pr.get("min_cents"), pr.get("max_cents")
            if lo and hi:
                j["salary_min"], j["salary_max"] = lo / 100, hi / 100
                j["salary_text"] = f"${lo/100:,.0f} - ${hi/100:,.0f}"
                break
        j["has_details"] = 1
        enrich(j)

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True) as client:
        await asyncio.gather(*(one(client, j) for j in need))
    db.upsert_jobs([j for j in need if j.get("has_details")])
    return jobs


# ---------------------------------------------------------------- aggregators

async def _adzuna(client, s, title_kw, locations):
    if not (s.get("adzuna_app_id") and s.get("adzuna_app_key")):
        return []
    out = []
    for where in (locations or [""])[:3]:
        params = {"app_id": s["adzuna_app_id"], "app_key": s["adzuna_app_key"], "results_per_page": 50,
                  "what_or": " ".join(title_kw)[:200], "content-type": "application/json"}
        if where and where.lower() != "remote":
            params["where"] = where
        r = await client.get("https://api.adzuna.com/v1/api/jobs/us/search/1", params=params, timeout=30)
        r.raise_for_status()
        for j in r.json().get("results", []):
            out.append({
                "id": f"adzuna:{j['id']}", "source": "adzuna", "company": (j.get("company") or {}).get("display_name", ""),
                "title": strip_html(j.get("title", "")), "location": (j.get("location") or {}).get("display_name", ""),
                "url": j.get("redirect_url"), "posted_at": j.get("created"),
                "description": strip_html(j.get("description", "")),
                "salary_min": j.get("salary_min") if not j.get("salary_is_predicted") == "1" else None,
                "salary_max": j.get("salary_max") if not j.get("salary_is_predicted") == "1" else None,
                "employment_type": j.get("contract_time"), "has_details": 1,
            })
    return out


async def _usajobs(client, s, title_kw, locations):
    if not (s.get("usajobs_api_key") and s.get("usajobs_email")):
        return []
    headers = {"Host": "data.usajobs.gov", "User-Agent": s["usajobs_email"], "Authorization-Key": s["usajobs_api_key"]}
    out = []
    for kw in title_kw[:3]:
        params = {"Keyword": kw, "ResultsPerPage": 100}
        locs = [l for l in locations if l.lower() != "remote"]
        if locs:
            params["LocationName"] = ";".join(locs[:5])
        r = await client.get("https://data.usajobs.gov/api/search", params=params, headers=headers, timeout=30)
        r.raise_for_status()
        for item in r.json().get("SearchResult", {}).get("SearchResultItems", []):
            d = item.get("MatchedObjectDescriptor", {})
            pay = (d.get("PositionRemuneration") or [{}])[0]
            lo, hi = _f(pay.get("MinimumRange")), _f(pay.get("MaximumRange"))
            if lo and pay.get("RateIntervalCode") == "PH":
                lo, hi = lo * 2080, (hi or lo) * 2080
            details = d.get("UserArea", {}).get("Details", {})
            desc = "\n\n".join(filter(None, [d.get("QualificationSummary"), details.get("JobSummary"),
                                             details.get("MajorDuties") and "\n".join(details["MajorDuties"]),
                                             details.get("Requirements"), details.get("Education")]))
            out.append({
                "id": f"usajobs:{d.get('PositionID') or item.get('MatchedObjectId')}", "source": "usajobs",
                "company": d.get("OrganizationName", ""), "title": d.get("PositionTitle", ""),
                "location": d.get("PositionLocationDisplay", ""), "url": d.get("PositionURI"),
                "posted_at": d.get("PublicationStartDate"), "description": desc,
                "salary_min": lo, "salary_max": hi, "industry": "Government",
                "employment_type": ((d.get("PositionSchedule") or [{}])[0]).get("Name"), "has_details": 1,
            })
    return out


async def _remotive(client, s, title_kw, locations):
    if s.get("enable_remotive") != "1":
        return []
    out = []
    for kw in title_kw[:3]:
        r = await client.get("https://remotive.com/api/remote-jobs", params={"search": kw, "limit": 50}, timeout=30)
        r.raise_for_status()
        for j in r.json().get("jobs", []):
            out.append({
                "id": f"remotive:{j['id']}", "source": "remotive", "company": j.get("company_name", ""),
                "title": j.get("title", ""), "location": "Remote - " + (j.get("candidate_required_location") or ""),
                "remote": 1, "url": j.get("url"), "posted_at": j.get("publication_date"),
                "description": strip_html(j.get("description", "")), "salary_text": j.get("salary") or None,
                "employment_type": j.get("job_type"), "has_details": 1,
            })
    return out


async def _jsearch(client, s, title_kw, locations):
    if not s.get("jsearch_api_key"):
        return []
    headers = {"X-RapidAPI-Key": s["jsearch_api_key"], "X-RapidAPI-Host": "jsearch.p.rapidapi.com"}
    out = []
    for kw in title_kw[:2]:
        for loc in (locations or ["United States"])[:2]:
            q = f"{kw} in {loc}" if loc.lower() != "remote" else f"remote {kw}"
            r = await client.get("https://jsearch.p.rapidapi.com/search", headers=headers, timeout=40,
                                 params={"query": q, "page": 1, "num_pages": 1, "country": "us", "date_posted": "month"})
            r.raise_for_status()
            for j in r.json().get("data", []):
                lo, hi = j.get("job_min_salary"), j.get("job_max_salary")
                if lo and (j.get("job_salary_period") or "").upper() == "HOUR":
                    lo, hi = lo * 2080, (hi or lo) * 2080
                out.append({
                    "id": f"jsearch:{j['job_id']}", "source": "jsearch", "company": j.get("employer_name", ""),
                    "title": j.get("job_title", ""),
                    "location": ", ".join(filter(None, [j.get("job_city"), j.get("job_state")])) or j.get("job_country", ""),
                    "remote": int(bool(j.get("job_is_remote"))), "url": j.get("job_apply_link"),
                    "posted_at": j.get("job_posted_at_datetime_utc"), "description": j.get("job_description", ""),
                    "salary_min": lo, "salary_max": hi, "employment_type": j.get("job_employment_type"),
                    "has_details": 1,
                })
    return out


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


AGGREGATORS = {"adzuna": _adzuna, "usajobs": _usajobs, "remotive": _remotive, "jsearch": _jsearch}


async def fetch_aggregators(title_kw: list[str], locations: list[str]) -> dict[str, str]:
    """Query enabled aggregators live, store results. Returns {source: status} for the UI."""
    s = db.get_settings()
    status = {}
    industries = company_industry()

    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True) as client:
        async def run(name, fn):
            if _disabled(name, s):
                status[name] = "not configured"
                return
            try:
                jobs = await fn(client, s, title_kw, locations)
            except Exception as e:
                log.warning("aggregator %s failed: %s", name, e)
                status[name] = f"error: {str(e)[:120]}"
                return
            stamp = db.now()
            for j in jobs:
                j["fetched_at"] = stamp
                j.setdefault("industry", industries.get((j.get("company") or "").lower()))
                enrich(j)
            db.upsert_jobs(jobs)
            status[name] = f"{len(jobs)} postings"

        await asyncio.gather(*(run(n, f) for n, f in AGGREGATORS.items()))
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
    db.execute("DELETE FROM jobs WHERE source IN ('adzuna','usajobs','remotive','jsearch') AND fetched_at < ?",
               (week_ago,))
    return status


def _disabled(name, s) -> bool:
    return {
        "adzuna": not (s.get("adzuna_app_id") and s.get("adzuna_app_key")),
        "usajobs": not (s.get("usajobs_api_key") and s.get("usajobs_email")),
        "jsearch": not s.get("jsearch_api_key"),
        "remotive": s.get("enable_remotive") != "1",
    }[name]
