"""Download postings from every source and keep the JobPosting table in sync.

Entry points (all re-exported from jobfinder.scraper):
    refresh_all(force=False)               boards + Remotive + GitHub lists; used by `manage.py refresh_jobs`
    refresh_in_background_if_stale()       called by the search page
    search_keyword_sources(query, location, keys=...)  live keyword search on keyed APIs
    refresh_company_ratings(companies)     Glassdoor ratings for the given companies

Pages never call the last two directly: they start them with background.py.
"""
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from pathlib import Path

from django.db import close_old_connections, connection, transaction
from django.db.models import Count, Q
from django.utils import timezone

from ..models import Company, CompanyBoard, JobFetchLog, JobPosting
from . import glassdoor, sources, worker
from .conf import resolve_keys, setting
from .dedupe import mark_duplicates
from ..matching.features import fill_match_features
from ..matching.index import mark_changed, refresh_index
from .store import save_jobs

log = logging.getLogger("jobfinder.scraper")

COMPANIES_FILE = Path(__file__).resolve().parent / "companies.json"


# ---------------------------------------------------------------- company boards

def sync_companies_file():
    """Add a CompanyBoard row for each company in companies.json that isn't in the DB yet.

    Existing rows are left alone, so edits made in admin stick. Returns the number added.
    """
    added = 0
    companies = json.loads(COMPANIES_FILE.read_text(encoding="utf-8"))
    with transaction.atomic():  # one write to disk instead of one per company: much faster
        for c in companies:
            _, created = CompanyBoard.objects.get_or_create(
                ats=c["ats"], slug=c["slug"],
                defaults={"name": c["name"], "industry": c.get("industry", ""),
                          "host": c.get("host", "")},  # Workday boards need their host
            )
            added += created
    return added


def stale_boards(force=False):
    boards = CompanyBoard.objects.filter(is_active=True)
    if force:
        return list(boards)
    cutoff = timezone.now() - timedelta(hours=setting("BOARD_CACHE_HOURS"))
    return list(boards.filter(Q(last_fetched__isnull=True) | Q(last_fetched__lt=cutoff)))


def _store_board(board, jobs, stamp):
    created, updated = save_jobs(jobs, board=board, seen_at=stamp)
    # Anything from this board we didn't see this time was filled or taken down.
    closed = JobPosting.objects.filter(board=board, is_active=True, last_seen__lt=stamp).update(
        is_active=False
    )
    board.last_fetched, board.last_error, board.job_count = stamp, "", len(jobs)
    board.save(update_fields=["last_fetched", "last_error", "job_count"])
    return created, updated, closed


def refresh_boards(force=False, boards=None, report=None, dedupe=True):
    """Download stale (or all, with force) company boards. Returns a summary dict.

    HTTP downloads run in parallel threads; database writes happen one board at a
    time on the calling thread so SQLite never has two writers. Afterwards duplicate
    postings are re-marked (see dedupe.py) unless dedupe=False.
    """
    report = report or (lambda msg: None)
    boards = stale_boards(force) if boards is None else boards
    summary = {"boards": len(boards), "failed": 0, "created": 0, "updated": 0, "closed": 0}
    if not boards:
        return summary

    http = sources.session()
    with ThreadPoolExecutor(max_workers=setting("MAX_WORKERS")) as pool:
        futures = {pool.submit(sources.fetch_board, http, b): b for b in boards}
        for future in as_completed(futures):
            board, stamp = futures[future], timezone.now()
            try:
                jobs = future.result()
            except Exception as e:  # one bad board shouldn't stop the rest
                log.warning("board %s failed: %s", board.key, e)
                board.last_fetched, board.last_error = stamp, str(e)[:500]
                board.save(update_fields=["last_fetched", "last_error"])
                summary["failed"] += 1
                report(f"  FAILED {board}: {str(e)[:120]}")
                continue
            created, updated, closed = _store_board(board, jobs, stamp)
            summary["created"] += created
            summary["updated"] += updated
            summary["closed"] += closed
            report(f"  {board}: {len(jobs)} open ({created} new, {closed} closed)")
    if dedupe:
        summary["duplicates"] = mark_duplicates()
        fill_match_features(report=report)
    return summary


# ---------------------------------------------------------------- Remotive

def _fresh_log(source, query="", location="", hours=None):
    hours = setting("BOARD_CACHE_HOURS") if hours is None else hours
    return JobFetchLog.objects.filter(
        source=source, query=query, location=location, error="",
        fetched_at__gt=timezone.now() - timedelta(hours=hours),
    ).exists()


def refresh_remotive(force=False, report=None, dedupe=True):
    report = report or (lambda msg: None)
    if not setting("ENABLE_REMOTIVE") or (not force and _fresh_log("remotive")):
        return None
    stamp = timezone.now()
    try:
        jobs = sources.fetch_remotive(sources.session())
    except Exception as e:
        log.warning("remotive failed: %s", e)
        JobFetchLog.objects.create(source="remotive", fetched_at=stamp, error=str(e)[:500])
        report(f"  FAILED Remotive: {str(e)[:120]}")
        return None
    created, updated = save_jobs(jobs, seen_at=stamp)
    closed = JobPosting.objects.filter(
        source="remotive", is_active=True, last_seen__lt=stamp
    ).update(is_active=False)
    JobFetchLog.objects.create(source="remotive", fetched_at=stamp, job_count=len(jobs))
    report(f"  Remotive: {len(jobs)} open ({created} new, {closed} closed)")
    if dedupe:
        mark_duplicates()
        fill_match_features(report=report)
    return {"created": created, "updated": updated, "closed": closed}


# ---------------------------------------------------------------- GitHub job lists

def refresh_github_lists(force=False, report=None, dedupe=True):
    """Download every repo in GITHUB_LISTS (internship / new-grad lists) and save open postings.

    Postings that drop off the lists are closed, but only when every list downloaded,
    so one failed download doesn't close another list's jobs.
    """
    report = report or (lambda msg: None)
    repos = setting("GITHUB_LISTS")
    if not repos or (not force and _fresh_log("github")):
        return None
    stamp, http = timezone.now(), sources.session()
    created = updated = total = 0
    failed = False
    with ThreadPoolExecutor(max_workers=len(repos)) as pool:
        futures = {pool.submit(sources.fetch_github_list, http, repo): repo for repo in repos}
        for future in as_completed(futures):
            repo = futures[future]
            try:
                jobs = future.result()
            except Exception as e:
                log.warning("github list %s failed: %s", repo, e)
                JobFetchLog.objects.create(source="github", query=repo, fetched_at=stamp, error=str(e)[:500])
                report(f"  FAILED GitHub {repo}: {str(e)[:120]}")
                failed = True
                continue
            c, u = save_jobs(jobs, seen_at=stamp)
            created, updated, total = created + c, updated + u, total + len(jobs)
            report(f"  GitHub {repo}: {len(jobs)} open ({c} new)")
    closed = 0
    if not failed:
        closed = JobPosting.objects.filter(
            source="github", is_active=True, last_seen__lt=stamp
        ).update(is_active=False)
        JobFetchLog.objects.create(source="github", fetched_at=stamp, job_count=total)
    if dedupe:
        mark_duplicates()
        fill_match_features(report=report)
    return {"created": created, "updated": updated, "closed": closed}


def refresh_all(force=False, report=None):
    """Everything that doesn't need search keywords: Remotive, the GitHub lists and the company
    boards, then one duplicate pass. (Glassdoor ratings are not fetched here, only for search results;
    see background.start_ratings.)"""
    report = report or (lambda msg: None)
    sync_companies_file()
    # These two are a few downloads that bring in thousands of jobs in seconds, so they go
    # first: a new install has jobs to show while the company boards (many minutes) load.
    remotive = refresh_remotive(force=force, report=report, dedupe=False)
    github = refresh_github_lists(force=force, report=report, dedupe=False)
    summary = refresh_boards(force=force, report=report, dedupe=False)
    summary["remotive"], summary["github"] = remotive, github
    summary["duplicates"] = mark_duplicates()
    report(f"  {summary['duplicates']} duplicate postings hidden from search")
    summary["indexed"] = fill_match_features(report=report)
    from ..matching.semantic import download_model  # (here: matching imports this module)

    download_model(report)  # once; the index below then gets semantic vectors
    # Postings can also close, reopen, or stop being duplicates without their text changing.
    mark_changed()
    refresh_index()
    return summary


# ---------------------------------------------------------------- Glassdoor company ratings

def companies_needing_ratings(companies=None):
    """Companies with open postings whose Glassdoor info is missing or older than
    RATING_CACHE_DAYS. Companies with the most open postings come first."""
    cutoff = timezone.now() - timedelta(days=setting("RATING_CACHE_DAYS"))
    qs = Company.objects.filter(
        Q(glassdoor_checked_at__isnull=True) | Q(glassdoor_checked_at__lt=cutoff)
    )
    if companies is not None:
        qs = qs.filter(pk__in=[getattr(c, "pk", c) for c in companies])
    return qs.annotate(
        open_jobs=Count("postings", filter=Q(postings__is_active=True))
    ).filter(open_jobs__gt=0).order_by("-open_jobs")


def refresh_company_ratings(companies=None, keys=None, limit=None, report=None):
    """Look up Glassdoor ratings/details for companies that need them.

    `keys` defaults to the team-wide keys. Returns {"checked": n, "found": n, "failed": n},
    or None when Glassdoor isn't configured.
    """
    report = report or (lambda msg: None)
    keys = keys if keys is not None else resolve_keys()
    if not glassdoor.is_configured(keys):
        return None
    todo = companies_needing_ratings(companies)
    todo = list(todo[:limit] if limit else todo)
    summary = {"checked": len(todo), "found": 0, "failed": 0}
    if not todo:
        return summary

    http = sources.session(timeout=setting("SEARCH_TIMEOUT"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(glassdoor.company_details, http, keys, c): c for c in todo}
        for future in as_completed(futures):
            company = futures[future]
            company.glassdoor_checked_at = timezone.now()
            try:
                fields = future.result()
            except Exception as e:
                log.warning("glassdoor lookup for %s failed: %s", company, e)
                company.glassdoor_error = str(e)[:300]
                company.save(update_fields=["glassdoor_checked_at", "glassdoor_error"])
                summary["failed"] += 1
                continue
            company.glassdoor_error = "" if fields else "Not found on Glassdoor"
            for field, value in (fields or {}).items():
                # Keep what other sources filled in when Glassdoor has nothing for a field.
                if value not in (None, "", {}) or field.startswith("rating"):
                    setattr(company, field, value)
            company.save()
            if fields:
                summary["found"] += 1
                report(f"  {company}: {company.rating or 'no rating'}")
    return summary


# ---------------------------------------------------------------- background refresh

# A refresh isn't started again within this long, even if it left something stale (a site
# that is down, say).
RESTART_MINUTES = 5

_lock = threading.Lock()
_process = None     # the refresh, when it runs as its own process (the usual way: worker.py)
_thread = None      # the same on a thread, when it can't
_started = None     # when the last one started
_companies_stamp = None   # companies.json as last read (its modified time), so edits to it are picked up


def is_refreshing():
    return (_process is not None and _process.poll() is None) or (_thread is not None and _thread.is_alive())


def _run_in_background():
    try:
        close_old_connections()
        refresh_all()
    except Exception:
        log.exception("background job refresh failed")
    finally:
        connection.close()  # this thread's own DB connection


def refresh_in_background_if_stale():
    """Start refresh_all() in the background (in its own process) if boards are out of date.

    Returns True while a refresh is running, so the page can say results are updating.
    Does nothing (returns False) when settings.JOB_FETCH["AUTO_REFRESH"] is False.
    """
    global _process, _thread, _started, _companies_stamp
    if not setting("AUTO_REFRESH"):
        return False
    with _lock:
        if is_refreshing():
            return True
        now = timezone.now()
        if _started and now - _started < timedelta(minutes=RESTART_MINUTES):
            return False
        # Add companies from companies.json: on a new database, and whenever the file has changed
        # (someone added companies and pulled the update), not only the first time.
        stamp = COMPANIES_FILE.stat().st_mtime_ns
        if stamp != _companies_stamp or not CompanyBoard.objects.exists():
            sync_companies_file()
            _companies_stamp = stamp
        remotive_due = setting("ENABLE_REMOTIVE") and not _fresh_log("remotive")
        github_due = bool(setting("GITHUB_LISTS")) and not _fresh_log("github")
        # Postings saved before resume matching existed still need indexing.
        index_due = JobPosting.objects.filter(is_active=True, skills__isnull=True).exists()
        if not stale_boards() and not remotive_due and not github_due and not index_due:
            return False
        _started = now
        if not connection.is_in_memory_db():  # another process couldn't see the tests' database
            try:
                _process = worker.start()
                return True
            except OSError:
                log.exception("could not start the refresh process; using a thread")
        _thread = threading.Thread(target=_run_in_background, name="job-refresh", daemon=True)
        _thread.start()
        return True


def start_first_download():
    """When the app starts with no jobs at all (a new install), begin downloading right away
    instead of waiting for someone to open the search page. Returns True if it is running."""
    if JobPosting.objects.exists():
        return False
    return refresh_in_background_if_stale()


# ---------------------------------------------------------------- keyword APIs

def normalize_search(query, location=""):
    """(query, location) the way JobFetchLog stores them."""
    return (query or "").strip().lower()[:200], (location or "").strip().lower()[:200]


def search_keyword_sources(query, location="", force=False, keys=None):
    """Ask Adzuna / USAJOBS / JSearch / Glassdoor (whichever have keys) for `query`.

    `keys` is a dict from conf.resolve_keys(); defaults to the configured keys.
    Results are saved as JobPosting rows, so the normal search query picks them up.
    The same (source, query, location) is only asked once per QUERY_CACHE_HOURS.
    Returns {source: "N postings" | "cached" | "error: ..."}. Waits for every source, so
    pages use background.start_keyword_search instead.
    """
    return run_keyword_search(query, location, force, keys)[0]


def run_keyword_search(query, location="", force=False, keys=None):
    """search_keyword_sources, returning (status, number of new postings)."""
    keys = keys if keys is not None else resolve_keys()
    query, location = normalize_search(query, location)
    names = sources.configured_keyword_sources(keys)
    if not query or not names:
        return {}, 0
    status = {}
    created = updated = 0
    todo = []
    for name in names:
        if not force and _fresh_log(name, query, location, setting("QUERY_CACHE_HOURS")):
            status[name] = "cached"
        else:
            todo.append(name)
    if not todo:
        return status, 0

    http = sources.session(timeout=setting("SEARCH_TIMEOUT"))
    with ThreadPoolExecutor(max_workers=len(todo)) as pool:
        futures = {
            pool.submit(sources.KEYWORD_SOURCES[n][0], http, query, location, keys): n for n in todo
        }
        for future in as_completed(futures):
            name, stamp = futures[future], timezone.now()
            try:
                jobs = future.result()
            except Exception as e:
                log.warning("%s search failed: %s", name, e)
                JobFetchLog.objects.create(source=name, query=query, location=location,
                                           fetched_at=stamp, error=str(e)[:500])
                status[name] = f"error: {str(e)[:120]}"
                continue
            c, u = save_jobs(jobs, seen_at=stamp)
            created, updated = created + c, updated + u
            JobFetchLog.objects.create(source=name, query=query, location=location,
                                       fetched_at=stamp, job_count=len(jobs))
            status[name] = f"{len(jobs)} postings"

    # Keyword results aren't re-checked like boards are, so hide ones nobody has seen in a while.
    cutoff = timezone.now() - timedelta(days=setting("KEYWORD_RESULT_DAYS"))
    closed = JobPosting.objects.filter(
        source__in=list(sources.KEYWORD_SOURCES), is_active=True, last_seen__lt=cutoff
    ).update(is_active=False)
    if created or updated or closed:
        # New aggregator results often repeat postings we already have from company boards.
        mark_duplicates()
        fill_match_features()
    return status, created
