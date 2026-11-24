"""Ask outside APIs on background threads, so pages never wait for them.

A page shows what is already in the database, plus what could be looked up
(keyword_search_due, ratings_due). The browser then asks /search/updates/, which starts the
work (start_keyword_search, start_ratings), until it is done (static/js/live-updates.js).
Pages don't start it themselves because the browser may load one that nobody looks at
(static/js/prefetch.js), and lookups cost API calls.

What is running is kept in memory, per server process. If the process stops, the work is
simply started again by the next page that needs it.
"""
import logging
import threading
from collections import OrderedDict
from datetime import timedelta

from django.db import close_old_connections, connection
from django.utils import timezone

from . import glassdoor, refresh, sources
from .conf import resolve_keys, setting
from ..models import JobFetchLog

log = logging.getLogger("jobfinder.scraper")

# A source that just failed isn't asked the same thing again for this long.
RETRY_MINUTES = 5
MAX_AT_ONCE = 4     # tasks; more wait their turn
MAX_RESULTS = 200   # finished searches remembered

_lock = threading.Lock()
_slots = threading.Semaphore(MAX_AT_ONCE)
_searches = set()           # (query, location) being asked about
_results = OrderedDict()    # (query, location) -> whether the last search added postings
_companies = set()          # ids of companies being looked up on Glassdoor


def _spawn(work):
    """Run work() on its own thread. (Tests replace this to run it right away.)"""

    def run():
        with _slots:
            try:
                close_old_connections()
                work()
            except Exception:
                log.exception("background lookup failed")
            finally:
                connection.close()  # this thread's own DB connection

    threading.Thread(target=run, name="job-lookup", daemon=True).start()


# ---------------------------------------------------------------- keyword search

def _due(query, location, keys):
    """Whether any configured source should be asked about this search now."""
    names = sources.configured_keyword_sources(keys)
    if not query or not names:
        return False
    logs = JobFetchLog.objects.filter(source__in=names, query=query, location=location)
    now = timezone.now()
    answered = logs.filter(error="", fetched_at__gt=now - timedelta(hours=setting("QUERY_CACHE_HOURS")))
    failed = logs.exclude(error="").filter(fetched_at__gt=now - timedelta(minutes=RETRY_MINUTES))
    settled = set(answered.values_list("source", flat=True)) | set(failed.values_list("source", flat=True))
    return bool(set(names) - settled)


def keyword_search_due(query, location="", keys=None):
    """Whether a search is being asked about, or should be. Starts nothing."""
    key = refresh.normalize_search(query, location)
    return key in _searches or _due(*key, keys if keys is not None else resolve_keys())


def start_keyword_search(query, location="", keys=None):
    """Start asking the keyed APIs about a search, if it's due. Returns True while it is
    being asked, so the page knows to check back."""
    keys = keys if keys is not None else resolve_keys()
    key = refresh.normalize_search(query, location)
    if key in _searches:
        return True
    if not _due(*key, keys):
        return False
    with _lock:
        if key in _searches:
            return True
        _searches.add(key)

    def work():
        added = False
        try:
            _, created = refresh.run_keyword_search(*key, keys=keys)
            added = created > 0
        finally:
            with _lock:
                _results[key] = added
                _results.move_to_end(key)
                while len(_results) > MAX_RESULTS:
                    _results.popitem(last=False)
                _searches.discard(key)

    _spawn(work)
    return True


def keyword_search_status(query, location=""):
    """{"running": bool, "added": whether the finished search saved new postings}"""
    key = refresh.normalize_search(query, location)
    with _lock:
        return {"running": key in _searches, "added": _results.get(key, False)}


# ---------------------------------------------------------------- Glassdoor ratings

def ratings_due(companies, keys=None):
    """Ids of the companies (or ids) whose rating should be looked up, at most
    RATINGS_PER_SEARCH. Starts nothing."""
    companies = [c for c in companies if c]
    if not companies or not glassdoor.is_configured(keys if keys is not None else resolve_keys()):
        return []
    return list(refresh.companies_needing_ratings(companies).values_list("pk", flat=True)[
        :setting("RATINGS_PER_SEARCH")])


def start_ratings(companies, keys=None):
    """Start looking up the Glassdoor ratings these companies need (at most
    RATINGS_PER_SEARCH). Returns the ids being looked up, including ones another page started."""
    keys = keys if keys is not None else resolve_keys()
    needed = ratings_due(companies, keys)
    with _lock:
        new = [pk for pk in needed if pk not in _companies]
        _companies.update(new)
    if new:
        def work():
            try:
                refresh.refresh_company_ratings(companies=new, keys=keys)
            finally:
                with _lock:
                    _companies.difference_update(new)

        _spawn(work)
    return needed


def ratings_running(ids):
    """The ids among `ids` still being looked up."""
    with _lock:
        return [pk for pk in ids if pk in _companies]
