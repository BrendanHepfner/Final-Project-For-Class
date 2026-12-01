"""Where postings come from. Every source is a public API or an official job-board feed.

Each fetch function downloads one source and returns a list of *normalized job dicts*
(see NORMALIZED_KEYS below). Nothing in this file touches the database; store.py does that.

Company boards (no key needed; companies are CompanyBoard rows):
    Greenhouse, Lever, Ashby, Workday, SmartRecruiters
Aggregators:
    Remotive  - remote jobs, no key. Downloaded in full with the boards (their API asks
                for no more than a few calls a day, so it is never queried per search).
    GitHub    - community-kept internship / new-grad lists (SimplifyJobs, vanshb03).
                No key; one JSON file per repo, downloaded with the boards.
    Adzuna, USAJOBS, JSearch, Glassdoor - need API keys (environment variables, read in
                settings.py). Queried live with the search keywords; results
                cached in JobFetchLog.
"""
import logging
import time
from datetime import datetime, timedelta

import requests
from django.utils import timezone

from . import glassdoor
from .conf import setting
from .text import strip_html, to_date, to_float

log = logging.getLogger("jobfinder.scraper")

# Every fetch function returns dicts with (a subset of) these keys. store.py maps them
# onto JobPosting fields; enrich.py fills in whatever is missing.
NORMALIZED_KEYS = (
    "external_id",      # "<source>:<board slug>:<id>" or "<source>:<id>" - unique
    "source",           # JobPosting.Source value
    "title", "company", "location", "apply_url", "description",
    "date_posted", "expires_at",            # datetime.date or None
    "salary_min", "salary_max",             # yearly USD or None
    "salary_text",
    "employment_type",  # the source's own wording ("Full-time", "Intern"...); enrich maps it
    "workplace",        # the source's own on-site/remote/hybrid wording, if any
    "remote",           # True if the source says it's remote
    "industry",
    "level_hint",       # experience level the source states outright (beats guessing from the title)
    "degree_hint",      # degree the source states outright, used when the description names none
    "raw_data",         # the source's original record, minus long description HTML
    "employer_info",    # optional dict of Company fields the source knows (Glassdoor rating...)
)

HOURS_PER_YEAR = 2080


def session(timeout=None):
    """A requests.Session with our User-Agent. `timeout` (seconds) applies to every request."""
    s = requests.Session()
    s.headers.update({"User-Agent": setting("USER_AGENT"), "Accept": "application/json"})
    s.job_timeout = timeout or setting("TIMEOUT")
    return s


def _get_json(http, url, **kwargs):
    kwargs.setdefault("timeout", getattr(http, "job_timeout", setting("TIMEOUT")))
    r = http.get(url, **kwargs)
    r.raise_for_status()
    return r.json()


RATE_LIMIT_WAITS = (2, 5, 10, 20)  # seconds to wait after each 429 before trying again


def _post_json(http, url, **kwargs):
    """POST and return JSON. Workday answers 429 when a big board is paged quickly,
    so wait and retry (honouring Retry-After) instead of failing the whole board."""
    kwargs.setdefault("timeout", getattr(http, "job_timeout", setting("TIMEOUT")))
    for wait in RATE_LIMIT_WAITS + (None,):
        r = http.post(url, **kwargs)
        if r.status_code != 429 or wait is None:
            break
        retry_after = r.headers.get("Retry-After", "")
        time.sleep(min(int(retry_after), 60) if retry_after.isdigit() else wait)
    r.raise_for_status()
    return r.json()


def _yearly(lo, hi, interval):
    """Turn hourly pay into yearly pay."""
    if lo and "hour" in (interval or "").lower():
        return lo * HOURS_PER_YEAR, (hi or lo) * HOURS_PER_YEAR
    return lo, hi


def _range_text(lo, hi):
    if lo and hi:
        return f"${lo:,.0f} - ${hi:,.0f}" if lo != hi else f"${lo:,.0f}"
    return ""


def _raw(record, *drop):
    """The source's record without the (already stored) long description fields."""
    return {k: v for k, v in record.items() if k not in drop} if isinstance(record, dict) else {}


def _days_ago(n):
    try:
        return timezone.localdate() - timedelta(days=int(n))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- company boards

def _greenhouse(board, data):
    out = []
    for j in data.get("jobs", []):
        out.append({
            "external_id": f"greenhouse:{board.slug}:{j['id']}", "source": "greenhouse",
            "company": board.name, "industry": board.industry,
            "title": j.get("title", ""), "location": (j.get("location") or {}).get("name", ""),
            "apply_url": j.get("absolute_url"),
            "date_posted": to_date(j.get("first_published") or j.get("updated_at")),
            "expires_at": to_date(j.get("application_deadline")),
            "description": strip_html(j.get("content", "")),
            "raw_data": _raw(j, "content"),
        })
    return out


def _lever(board, data):
    out = []
    for j in data if isinstance(data, list) else []:
        cats = j.get("categories") or {}
        desc = j.get("descriptionPlain") or strip_html(j.get("description", ""))
        for section in j.get("lists") or []:
            desc += f"\n\n{section.get('text', '')}\n{strip_html(section.get('content', ''))}"
        desc += "\n\n" + (j.get("additionalPlain") or "")
        pay = j.get("salaryRange") or {}
        lo, hi = _yearly(pay.get("min"), pay.get("max"), pay.get("interval"))
        locations = cats.get("allLocations") or [cats.get("location", "")]
        out.append({
            "external_id": f"lever:{board.slug}:{j['id']}", "source": "lever",
            "company": board.name, "industry": board.industry,
            "title": j.get("text", ""), "location": "; ".join(l for l in locations if l),
            "workplace": j.get("workplaceType") or "",
            "apply_url": j.get("hostedUrl") or j.get("applyUrl"),
            "date_posted": to_date(j.get("createdAt")),
            "description": desc.strip(),
            "salary_min": lo, "salary_max": hi, "salary_text": _range_text(lo, hi),
            "employment_type": cats.get("commitment"),
            "raw_data": _raw(j, "description", "descriptionPlain", "descriptionBody",
                             "descriptionBodyPlain", "lists", "additional", "additionalPlain",
                             "opening", "openingPlain"),
        })
    return out


def _ashby(board, data):
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        lo = hi = None
        comp = j.get("compensation") or {}
        for part in comp.get("summaryComponents") or []:
            if part.get("compensationType") == "Salary":
                lo, hi = _yearly(part.get("minValue"), part.get("maxValue"), part.get("interval"))
        locations = [j.get("location", "")] + [
            s.get("location", "") for s in j.get("secondaryLocations") or []
        ]
        out.append({
            "external_id": f"ashby:{board.slug}:{j['id']}", "source": "ashby",
            "company": board.name, "industry": board.industry,
            "title": j.get("title", ""), "location": "; ".join(l for l in locations if l),
            "remote": bool(j.get("isRemote")), "workplace": j.get("workplaceType") or "",
            "apply_url": j.get("jobUrl") or j.get("applyUrl"),
            "date_posted": to_date(j.get("publishedAt")),
            "description": j.get("descriptionPlain") or strip_html(j.get("descriptionHtml", "")),
            "salary_min": lo, "salary_max": hi,
            "salary_text": comp.get("compensationTierSummary")
            or comp.get("scrapeableCompensationSalarySummary") or _range_text(lo, hi),
            "employment_type": j.get("employmentType"),
            "raw_data": _raw(j, "descriptionPlain", "descriptionHtml"),
        })
    return out


BOARD_APIS = {
    # content=true makes Greenhouse include descriptions in the list (one request per company).
    "greenhouse": ("https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", _greenhouse),
    "lever": ("https://api.lever.co/v0/postings/{slug}?mode=json", _lever),
    "ashby": ("https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true", _ashby),
}


def _workday_posted(text):
    """Workday says "Posted Today", "Posted Yesterday", "Posted 3 Days Ago", "Posted 30+ Days Ago"."""
    text = (text or "").lower()
    if "today" in text:
        return _days_ago(0)
    if "yesterday" in text:
        return _days_ago(1)
    digits = "".join(c for c in text if c.isdigit())
    return _days_ago(digits) if digits else None


def fetch_workday(http, board):
    """Workday career sites. List only: Workday has no descriptions in its list API,
    so these postings are searchable by title/company/location but not description."""
    tenant, site = board.slug.split("/", 1)
    api = f"https://{board.host}/wday/cxs/{tenant}/{site}/jobs"
    out, offset, limit, total = [], 0, 20, None
    while offset < setting("MAX_JOBS_PER_BOARD"):
        data = _post_json(http, api, json={"appliedFacets": {}, "limit": limit,
                                           "offset": offset, "searchText": ""})
        page = data.get("jobPostings") or []
        if total is None:
            total = data.get("total") or 0  # Workday only reports the total on the first page
        for j in page:
            path = j.get("externalPath") or ""
            out.append({
                "external_id": f"workday:{board.slug}:{path.rsplit('_', 1)[-1] or path}",
                "source": "workday", "company": board.name, "industry": board.industry,
                "title": j.get("title", ""), "location": j.get("locationsText", ""),
                "apply_url": f"https://{board.host}/{site}{path}",
                "date_posted": _workday_posted(j.get("postedOn")),
                "description": "", "raw_data": j,
            })
        offset += limit
        if len(page) < limit or offset >= total:
            break
    return out


def fetch_smartrecruiters(http, board):
    """SmartRecruiters company boards. List only (no descriptions), like Workday."""
    api = f"https://api.smartrecruiters.com/v1/companies/{board.slug}/postings"
    out, offset, limit = [], 0, 100
    while offset < setting("MAX_JOBS_PER_BOARD"):
        data = _get_json(http, api, params={"limit": limit, "offset": offset})
        page = data.get("content") or []
        for j in page:
            loc = j.get("location") or {}
            out.append({
                "external_id": f"smartrecruiters:{board.slug}:{j['id']}",
                "source": "smartrecruiters", "company": board.name,
                "industry": board.industry or (j.get("industry") or {}).get("label", ""),
                "title": j.get("name", ""),
                "location": loc.get("fullLocation") or ", ".join(
                    filter(None, [loc.get("city"), loc.get("region"), loc.get("country", "").upper()])),
                "remote": bool(loc.get("remote")), "workplace": "hybrid" if loc.get("hybrid") else "",
                "apply_url": f"https://jobs.smartrecruiters.com/{board.slug}/{j['id']}",
                "date_posted": to_date(j.get("releasedDate")),
                "employment_type": (j.get("typeOfEmployment") or {}).get("label"),
                "description": "", "raw_data": j,
            })
        offset += limit
        if len(page) < limit or offset >= (data.get("totalFound") or 0):
            break
    return out


def fetch_board(http, board):
    """Download every open posting on one CompanyBoard. Raises on network/HTTP errors."""
    if board.ats == "workday":
        return fetch_workday(http, board)
    if board.ats == "smartrecruiters":
        return fetch_smartrecruiters(http, board)
    url, parse = BOARD_APIS[board.ats]
    return parse(board, _get_json(http, url.format(slug=board.slug)))


# ---------------------------------------------------------------- aggregators

def fetch_remotive(http):
    """Every job on Remotive (all remote). No key needed."""
    data = _get_json(http, "https://remotive.com/api/remote-jobs")
    out = []
    for j in data.get("jobs", []):
        region = j.get("candidate_required_location") or "Anywhere"
        out.append({
            "external_id": f"remotive:{j['id']}", "source": "remotive",
            "company": j.get("company_name", ""), "title": j.get("title", ""),
            "location": f"Remote - {region}", "remote": True,
            "apply_url": j.get("url"), "date_posted": to_date(j.get("publication_date")),
            "description": strip_html(j.get("description", "")),
            "salary_text": j.get("salary") or "", "employment_type": j.get("job_type"),
            "industry": j.get("category") or "",
            "raw_data": _raw(j, "description"),
            "employer_info": {"logo_url": j.get("company_logo") or ""},
        })
    return out


# ---------------------------------------------------------------- GitHub job lists

GITHUB_DEGREES = {"associate's": "associate", "bachelor's": "bachelor", "master's": "master", "phd": "phd"}
DEGREE_ORDER = ["associate", "bachelor", "master", "phd"]


def github_list_url(repo):
    return f"https://raw.githubusercontent.com/{repo}/dev/.github/scripts/listings.json"


def fetch_github_list(http, repo):
    """Open postings from one GitHub job list repo ("owner/name").

    These repos (github.com/SimplifyJobs/Summer2027-Internships and friends) keep every
    listing in .github/scripts/listings.json: company, title, locations, apply link, date,
    and whether it's still open. There's no description. Internship repos give each
    listing a term ("Summer 2027"); new-grad repos don't, so we tag those entry level.
    """
    data = _get_json(http, github_list_url(repo))
    owner = repo.split("/")[0]
    oldest = timezone.now().timestamp() - setting("GITHUB_MAX_AGE_DAYS") * 86400
    tz = timezone.get_current_timezone()
    out = []
    for j in data if isinstance(data, list) else []:
        if not j.get("active") or not j.get("is_visible", True) or not j.get("url") or not j.get("id"):
            continue
        posted = j.get("date_posted") or 0
        if posted and posted < oldest:
            continue
        internship = bool(j.get("terms") or j.get("season")) or "intern" in repo.lower()
        degrees = [GITHUB_DEGREES.get(str(d).lower()) for d in j.get("degrees") or []]
        degrees = [d for d in degrees if d]
        out.append({
            # The ids are UUIDs, so they stay the same when the repo is renamed next year.
            "external_id": f"github:{owner}:{j['id']}", "source": "github",
            "company": j.get("company_name", ""), "title": j.get("title", ""),
            "location": "; ".join(j.get("locations") or []),
            "apply_url": j["url"],
            "date_posted": datetime.fromtimestamp(posted, tz).date() if posted else None,
            "description": "",
            "employment_type": "Internship" if internship else "Full-time",
            "level_hint": "intern" if internship else "entry",
            "degree_hint": min(degrees, key=DEGREE_ORDER.index) if degrees else "",
            "industry": j.get("category") or "",
            # Whole record: terms ("Summer 2027"), sponsorship, degrees, date_updated...
            "raw_data": {**j, "repo": repo},
        })
    return out


# Keyword sources take (http, query, location, keys). `keys` is a dict in settings.JOB_FETCH
# naming (see conf.resolve_keys).

def fetch_adzuna(http, query, location, keys):
    data = _get_json(
        http,
        "https://api.adzuna.com/v1/api/jobs/us/search/1",
        params={
            "app_id": keys["ADZUNA_APP_ID"], "app_key": keys["ADZUNA_APP_KEY"],
            "results_per_page": 50, "what": query, "content-type": "application/json",
            **({"where": location} if location and location.lower() != "remote" else {}),
        },
    )
    out = []
    for j in data.get("results", []):
        predicted = str(j.get("salary_is_predicted")) == "1"  # Adzuna's guess, not the employer's
        out.append({
            "external_id": f"adzuna:{j['id']}", "source": "adzuna",
            "company": (j.get("company") or {}).get("display_name", ""),
            "title": strip_html(j.get("title", "")),
            "location": (j.get("location") or {}).get("display_name", ""),
            "apply_url": j.get("redirect_url"), "date_posted": to_date(j.get("created")),
            "description": strip_html(j.get("description", "")),
            "salary_min": None if predicted else j.get("salary_min"),
            "salary_max": None if predicted else j.get("salary_max"),
            "employment_type": j.get("contract_time"),
            "industry": (j.get("category") or {}).get("label", ""),
            "raw_data": _raw(j, "description"),
        })
    return out


def fetch_usajobs(http, query, location, keys):
    params = {"Keyword": query, "ResultsPerPage": 100}
    if location and location.lower() != "remote":
        params["LocationName"] = location
    data = _get_json(
        http, "https://data.usajobs.gov/api/search", params=params,
        headers={"Host": "data.usajobs.gov", "User-Agent": keys["USAJOBS_EMAIL"],
                 "Authorization-Key": keys["USAJOBS_API_KEY"]},
    )
    out = []
    for item in data.get("SearchResult", {}).get("SearchResultItems", []):
        d = item.get("MatchedObjectDescriptor", {})
        pay = (d.get("PositionRemuneration") or [{}])[0]
        lo, hi = to_float(pay.get("MinimumRange")), to_float(pay.get("MaximumRange"))
        if pay.get("RateIntervalCode") == "PH":
            lo, hi = _yearly(lo, hi, "hour")
        details = d.get("UserArea", {}).get("Details", {})
        desc = "\n\n".join(filter(None, [
            d.get("QualificationSummary"), details.get("JobSummary"),
            "\n".join(details.get("MajorDuties") or []), details.get("Requirements"),
            details.get("Education"),
        ]))
        out.append({
            "external_id": f"usajobs:{d.get('PositionID') or item.get('MatchedObjectId')}",
            "source": "usajobs", "company": d.get("OrganizationName", ""),
            "title": d.get("PositionTitle", ""), "location": d.get("PositionLocationDisplay", ""),
            "apply_url": d.get("PositionURI"),
            "date_posted": to_date(d.get("PublicationStartDate")),
            "expires_at": to_date(d.get("ApplicationCloseDate")),
            "description": desc, "salary_min": lo, "salary_max": hi,
            "salary_text": _range_text(lo, hi), "industry": "Government",
            "employment_type": ((d.get("PositionSchedule") or [{}])[0]).get("Name"),
            "raw_data": item,
        })
    return out


def fetch_jsearch(http, query, location, keys):
    q = f"remote {query}" if location.lower() == "remote" else f"{query} in {location or 'United States'}"
    data = _get_json(
        http, "https://jsearch.p.rapidapi.com/search",
        headers={"X-RapidAPI-Key": keys["JSEARCH_API_KEY"],
                 "X-RapidAPI-Host": "jsearch.p.rapidapi.com"},
        params={"query": q, "page": 1, "num_pages": 1, "country": "us", "date_posted": "month"},
    )
    out = []
    for j in data.get("data", []):
        lo, hi = _yearly(j.get("job_min_salary"), j.get("job_max_salary"), j.get("job_salary_period"))
        out.append({
            "external_id": f"jsearch:{j['job_id']}", "source": "jsearch",
            "company": j.get("employer_name", ""), "title": j.get("job_title", ""),
            "location": ", ".join(filter(None, [j.get("job_city"), j.get("job_state")]))
            or j.get("job_country", ""),
            "remote": bool(j.get("job_is_remote")), "apply_url": j.get("job_apply_link"),
            "date_posted": to_date(j.get("job_posted_at_datetime_utc")),
            "expires_at": to_date(j.get("job_offer_expiration_datetime_utc")),
            "description": j.get("job_description", ""),
            "salary_min": lo, "salary_max": hi, "salary_text": _range_text(lo, hi),
            "employment_type": j.get("job_employment_type"),
            "raw_data": _raw(j, "job_description"),
            "employer_info": {"logo_url": j.get("employer_logo") or "",
                              "website": j.get("employer_website") or ""},
        })
    return out


def fetch_glassdoor(http, query, location, keys):
    """Glassdoor job search through the omkarcloud glassdoor-scraper API (see glassdoor.py).

    Listings carry only a snippet, not the full description.
    """
    params = {"query": query, "sort": "relevant"}
    if location and location.lower() == "remote":
        params["remote_only"] = "true"
    elif location:
        params["location"] = location
    data = glassdoor.get(http, keys, "/jobs/search", params)
    out = []
    for j in data.get("jobs", []):
        company, salary = j.get("company") or {}, j.get("salary") or {}
        lo, hi = _yearly(to_float(salary.get("min")), to_float(salary.get("max")), salary.get("period"))
        if salary.get("currency") not in (None, "", "USD"):
            lo = hi = None  # only store US dollar pay in the number columns
        out.append({
            "external_id": f"glassdoor:{j['id']}", "source": "glassdoor",
            "company": company.get("name", ""), "title": j.get("title", ""),
            "location": (j.get("location") or {}).get("name", ""),
            "apply_url": j.get("link"), "date_posted": _days_ago(j.get("posted_days_ago")),
            "description": j.get("snippet") or "",
            "salary_min": lo, "salary_max": hi, "salary_text": _range_text(lo, hi),
            "employment_type": " ".join(str(a) for a in j.get("attributes") or []
                                        if isinstance(a, str)),
            "raw_data": j,
            "employer_info": glassdoor.listing_company_fields(company),
        })
    return out


# Sources queried with the user's keywords. Each is skipped unless its keys are set.
KEYWORD_SOURCES = {
    "adzuna": (fetch_adzuna, ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")),
    "usajobs": (fetch_usajobs, ("USAJOBS_API_KEY", "USAJOBS_EMAIL")),
    "jsearch": (fetch_jsearch, ("JSEARCH_API_KEY",)),
    "glassdoor": (fetch_glassdoor, None),  # None: uses glassdoor.is_configured()
}


def configured_keyword_sources(keys):
    names = []
    for name, (_, needed) in KEYWORD_SOURCES.items():
        ok = glassdoor.is_configured(keys) if needed is None else all(keys.get(k) for k in needed)
        if ok:
            names.append(name)
    return names
