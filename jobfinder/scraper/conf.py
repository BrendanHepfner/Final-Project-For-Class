"""Fetcher settings. Override any of these in settings.JOB_FETCH (see django_project/settings.py)."""
from django.conf import settings

DEFAULTS = {
    # Search page starts a background refresh when the company boards are older than
    # BOARD_CACHE_HOURS. Turn off to refresh only with `python manage.py refresh_jobs`.
    "AUTO_REFRESH": True,
    "BOARD_CACHE_HOURS": 6,
    # How long a keyword search on Adzuna/USAJOBS/JSearch/Glassdoor is reused before asking again.
    "QUERY_CACHE_HOURS": 6,
    # Keyword-search postings not seen again for this many days are hidden from search.
    "KEYWORD_RESULT_DAYS": 7,
    "ENABLE_REMOTIVE": True,
    # Community-kept internship / new-grad lists on GitHub (owner/repo). Each repo has a
    # machine-readable .github/scripts/listings.json. These repos are renamed every year
    # (Summer2027 -> Summer2028); GitHub redirects old names, but update this list then.
    # Set to [] to turn GitHub lists off.
    "GITHUB_LISTS": [
        "SimplifyJobs/Summer2027-Internships",
        "SimplifyJobs/New-Grad-Positions",
        "vanshb03/Summer2027-Internships",
        "vanshb03/New-Grad-2027",
    ],
    "GITHUB_MAX_AGE_DAYS": 180,  # skip listings posted longer ago than this (often stale)
    "MAX_WORKERS": 8,        # boards downloaded at the same time
    "MAX_JOBS_PER_BOARD": 1000,  # cap for paged boards (Workday, SmartRecruiters)
    "TIMEOUT": 45,           # seconds per HTTP request (board downloads)
    "SEARCH_TIMEOUT": 15,    # seconds per HTTP request made while a user waits on the search page
    "USER_AGENT": "UMJobHelper/1.0 (student job search class project)",
    # Glassdoor company ratings are only looked up for companies on a search results page.
    # A company's rating is reused for RATING_CACHE_DAYS before asking Glassdoor again, and
    # at most RATINGS_PER_SEARCH companies are looked up per page (each costs ~2 API calls).
    "RATING_CACHE_DAYS": 30,
    "RATINGS_PER_SEARCH": 25,
    "GLASSDOOR_RAPIDAPI_HOST": "best-glassdoor-scraper-free-1000-calls.p.rapidapi.com",
    # Optional API keys. Leave blank to skip that source.
    "ADZUNA_APP_ID": "",
    "ADZUNA_APP_KEY": "",
    "USAJOBS_API_KEY": "",
    "USAJOBS_EMAIL": "",
    "JSEARCH_API_KEY": "",
    "GLASSDOOR_API_URL": "",        # e.g. http://localhost:8000 when running glassdoor-scraper
    "GLASSDOOR_RAPIDAPI_KEY": "",
    # Resume matching (jobfinder/matching/). Pairing score weights, from the prototype.
    "WEIGHT_RESUME": 0.6,
    "WEIGHT_KEYWORD": 0.3,
    "WEIGHT_SALARY": 0.1,
    # Meaning-based matching with embedding vectors (matching/semantic.py): better resume fit
    # scores, and related postings when a keyword search finds few. False = the TF-IDF scores
    # from the prototype, as before. The model is downloaded by refresh_jobs.
    "SEMANTIC_MATCHING": True,
    "SEMANTIC_MODEL": "minishlab/potion-base-8M",
}

KEY_NAMES = (
    "ADZUNA_APP_ID", "ADZUNA_APP_KEY", "USAJOBS_API_KEY", "USAJOBS_EMAIL",
    "JSEARCH_API_KEY", "GLASSDOOR_API_URL", "GLASSDOOR_RAPIDAPI_KEY",
)


def setting(name):
    return getattr(settings, "JOB_FETCH", {}).get(name, DEFAULTS[name])


def resolve_keys():
    """The API keys set in settings.JOB_FETCH (environment variables), by name."""
    return {name: setting(name) for name in KEY_NAMES}
