"""Client for the omkarcloud glassdoor-scraper API (https://github.com/omkarcloud/glassdoor-scraper).

That project is a small web server that reads Glassdoor and answers JSON. Two ways to reach it:

  1. Run it yourself (free, no key): clone the repo, `pip install -r requirements.txt`,
     `python run.py`, and set GLASSDOOR_API_URL=http://localhost:8000
  2. The same API hosted on RapidAPI (free plan: 1,000 calls/month): set a RapidAPI key,
     team-wide (GLASSDOOR_RAPIDAPI_KEY env var) or per user on /profile/.

Used for:
  - extra job postings (sources.fetch_glassdoor -> /jobs/search)
  - company ratings and details (company_details -> /companies/autocomplete + /companies/details)
"""
from decimal import Decimal, InvalidOperation

from .conf import setting


def base(keys):
    """(base_url, headers) for the configured API, or (None, None) if not set up."""
    url = keys.get("GLASSDOOR_API_URL")
    if url:
        return url.rstrip("/"), {}
    key = keys.get("GLASSDOOR_RAPIDAPI_KEY")
    if key:
        host = setting("GLASSDOOR_RAPIDAPI_HOST")
        return f"https://{host}", {"X-RapidAPI-Key": key, "X-RapidAPI-Host": host}
    return None, None


def is_configured(keys):
    return base(keys)[0] is not None


def get(http, keys, path, params):
    url, headers = base(keys)
    if url is None:
        raise RuntimeError("Glassdoor is not configured")
    r = http.get(url + path, params=params, headers=headers,
                 timeout=getattr(http, "job_timeout", setting("TIMEOUT")))
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def _rating(value):
    try:
        d = Decimal(str(value)).quantize(Decimal("0.1"))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return d if 0 < d <= 5 else None


def _rate(value):
    """Percentages may come back as 0-1 or 0-100; store 0-100."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    v = v * 100 if v <= 1 else v
    return int(round(v)) if 0 <= v <= 100 else None


def _text(value):
    if isinstance(value, dict):
        value = value.get("name") or value.get("label") or ""
    return str(value or "").strip()


def listing_company_fields(company):
    """Company fields from the small `company` object on a job listing."""
    return {
        "glassdoor_id": str(company.get("id") or ""),
        "glassdoor_url": company.get("link") or "",
        "logo_url": company.get("logo") or "",
        "rating": _rating(company.get("rating")),
    }


def details_fields(d):
    """Company model fields from a /companies/details response."""
    ratings = d.get("ratings") or {}
    ceo = d.get("ceo") or {}
    counts = d.get("counts") or {}
    year = d.get("founded_year")
    return {
        "glassdoor_id": str(d.get("id") or ""),
        "glassdoor_url": d.get("link") or "",
        "website": d.get("website") or "",
        "logo_url": d.get("logo") or "",
        "description": _text(d.get("description")),
        "industry": _text(d.get("industry"))[:100],
        "sector": _text(d.get("sector"))[:100],
        "size": _text(d.get("size"))[:100],
        "revenue": _text(d.get("revenue"))[:100],
        "company_type": _text(d.get("type"))[:100],
        "headquarters": _text(d.get("headquarters"))[:200],
        "founded_year": int(year) if str(year or "").isdigit() and 1000 < int(year) < 3000 else None,
        "ceo_name": _text(ceo.get("name"))[:200],
        "rating": _rating(ratings.get("overall")),
        "rating_career_opportunities": _rating(ratings.get("career_opportunities")),
        "rating_compensation_benefits": _rating(ratings.get("compensation_and_benefits")),
        "rating_culture_values": _rating(ratings.get("culture_and_values")),
        "rating_diversity_inclusion": _rating(ratings.get("diversity_and_inclusion")),
        "rating_senior_management": _rating(ratings.get("senior_management")),
        "rating_work_life_balance": _rating(ratings.get("work_life_balance")),
        "ceo_approval_rate": _rate(ratings.get("ceo_approval_rate")),
        "recommend_to_friend_rate": _rate(ratings.get("recommend_to_friend_rate")),
        "reviews_count": counts.get("reviews") if isinstance(counts.get("reviews"), int) else None,
        "glassdoor_data": d,
    }


def find_company_id(http, keys, name):
    """Glassdoor employer id for a company name: an exact (case-insensitive) name match from
    autocomplete if there is one, else the first suggestion. None if nothing comes back."""
    data = get(http, keys, "/companies/autocomplete", {"query": name[:100]}) or {}
    companies = data.get("companies") or []
    for c in companies:
        if (c.get("name") or "").strip().lower() == name.strip().lower():
            return str(c["id"])
    return str(companies[0]["id"]) if companies else None


def company_details(http, keys, company):
    """Company model fields for a Company row, or None if Glassdoor doesn't know it."""
    gid = company.glassdoor_id or find_company_id(http, keys, company.name)
    if not gid:
        return None
    data = get(http, keys, "/companies/details", {"company": gid})
    return details_fields(data) if data else None
