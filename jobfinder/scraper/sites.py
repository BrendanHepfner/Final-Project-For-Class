"""Turn a careers website a user typed in (e.g. careers.roblox.com) into a CompanyBoard.

Most company careers pages are a skin over one of a few applicant-tracking systems
(ATS) that have public job APIs. We find which one, and the company's id on it:

  1. The URL itself is an ATS link (boards.greenhouse.io/roblox, jobs.lever.co/x, ...).
  2. The page's HTML links to an ATS board.
  3. Guess the id from the domain ("careers.roblox.com" -> "roblox") and ask each ATS
     whether it has a board by that name.

If none of that works, the site isn't supported (yet) and the user gets an error.
"""
import re
from urllib.parse import urlparse

from .conf import setting

# (ats, regex). Group "slug" is the company id; Workday also has "host" and "site".
ATS_PATTERNS = [
    ("greenhouse", re.compile(
        r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?(?P<slug>[A-Za-z0-9_-]+)", re.I)),
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/(?P<slug>[A-Za-z0-9_-]+)", re.I)),
    ("lever", re.compile(r"jobs(?:\.eu)?\.lever\.co/(?P<slug>[A-Za-z0-9_.-]+)", re.I)),
    ("lever", re.compile(r"api\.lever\.co/v0/postings/(?P<slug>[A-Za-z0-9_.-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/(?P<slug>[A-Za-z0-9_.%-]+)", re.I)),
    ("ashby", re.compile(r"api\.ashbyhq\.com/posting-api/job-board/(?P<slug>[A-Za-z0-9_.-]+)", re.I)),
    ("smartrecruiters", re.compile(
        r"(?:jobs|careers)\.smartrecruiters\.com/(?P<slug>[A-Za-z0-9_-]+)", re.I)),
    ("workday", re.compile(
        r"(?P<host>(?P<slug>[a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?(?P<site>[A-Za-z0-9_-]+)")),
]
# Path pieces that are never a company id.
NOT_SLUGS = {"embed", "jobs", "job", "v1", "api", "careers", "en-us", "search", "login", "oauth"}
# Subdomains / words to drop when guessing an id from a domain.
DOMAIN_NOISE = {"www", "careers", "career", "jobs", "job", "about", "work", "join", "apply", "boards"}

ATS_CHECK_URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json&limit=1",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1",
}


class SiteNotSupported(Exception):
    pass


def normalize_url(url):
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    return url


def find_in_text(text):
    """First ATS board found in a URL or HTML: dict(ats, slug, host) or None."""
    for ats, pattern in ATS_PATTERNS:
        for m in pattern.finditer(text or ""):
            slug = m.group("slug")
            if slug.lower() in NOT_SLUGS:
                continue
            if ats == "workday":
                return {"ats": ats, "slug": f"{slug}/{m.group('site')}", "host": m.group("host").lower()}
            return {"ats": ats, "slug": slug, "host": ""}
    return None


def guess_slugs(url):
    """Possible company ids from a domain: careers.roblox.com -> ["roblox"]."""
    host = urlparse(url).hostname or ""
    parts = [p for p in host.lower().split(".") if p and p not in DOMAIN_NOISE]
    if len(parts) > 1:
        parts = parts[:-1]  # drop the TLD
    guesses = []
    for p in parts[-1:] + parts[:-1]:
        for g in (p, p.replace("-", ""), p.capitalize()):
            if g and g not in guesses:
                guesses.append(g)
    return guesses


def _squash(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def board_exists(http, ats, slug):
    """True if `ats` has a board called `slug` that plausibly belongs to that company.

    Guessing can hit someone else's board (Greenhouse's "example" board is "Democorp"),
    so when the ATS tells us the company's name, the name has to match the slug.
    """
    try:
        r = http.get(ATS_CHECK_URLS[ats].format(slug=slug), timeout=setting("SEARCH_TIMEOUT"))
    except Exception:
        return False
    if r.status_code != 200:
        return False
    data = r.json() or {}
    name = ""
    if ats == "smartrecruiters":  # answers 200 with an empty list for unknown companies
        if not data.get("totalFound"):
            return False
        name = ((data.get("content") or [{}])[0].get("company") or {}).get("name", "")
    elif ats == "greenhouse":
        name = data.get("name", "")
    if name:
        a, b = _squash(name), _squash(slug)
        return bool(a and b) and (a in b or b in a)
    return True


def detect_board(http, url):
    """dict(ats, slug, host, name) for the job board behind `url`. Raises SiteNotSupported."""
    url = normalize_url(url)
    found = find_in_text(url)
    page = ""
    if not found:
        try:
            r = http.get(url, timeout=setting("SEARCH_TIMEOUT"),
                         headers={"User-Agent": "Mozilla/5.0 (compatible; UMJobHelper/1.0)",
                                  "Accept": "text/html,*/*"})
            page = r.text if r.ok else ""
            found = find_in_text(r.url) or find_in_text(page)
        except Exception:
            page = ""
    if not found:
        for slug in guess_slugs(url):
            for ats in ATS_CHECK_URLS:
                if board_exists(http, ats, slug):
                    found = {"ats": ats, "slug": slug, "host": ""}
                    break
            if found:
                break
    if not found:
        raise SiteNotSupported(
            "We couldn't find a job board we can read on that site. We support careers pages "
            "run by Greenhouse, Lever, Ashby, Workday and SmartRecruiters. Try pasting the "
            "link of one job posting from the site instead."
        )
    found["name"] = company_name(page, found["slug"])
    return found


def company_name(page, slug):
    """Best-effort display name: the page's og:site_name, else the id title-cased."""
    m = re.search(r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']{2,80})', page or "", re.I)
    if m:
        return m.group(1).strip()
    base = slug.split("/")[0]
    return re.sub(r"[-_]+", " ", base).strip().title() or base


def add_company_site(user, url):
    """Find the board behind `url`, save it for `user`, and download its jobs now.

    Returns (UserCompanySite, refresh summary). Raises SiteNotSupported.
    Boards are shared: if the board already exists it's reused (and switched back on).
    """
    from ..models import CompanyBoard, UserCompanySite
    from . import sources
    from .refresh import refresh_boards

    url = normalize_url(url)
    found = detect_board(sources.session(timeout=setting("SEARCH_TIMEOUT")), url)
    board, created = CompanyBoard.objects.get_or_create(
        ats=found["ats"], slug=found["slug"],
        defaults={"name": found["name"], "host": found["host"], "careers_url": url[:500]},
    )
    if not board.is_active:
        board.is_active = True
        board.save(update_fields=["is_active"])
    site, _ = UserCompanySite.objects.get_or_create(user=user, board=board, defaults={"url": url[:500]})
    if board.ats in PAGED_ATS:
        # Workday/SmartRecruiters hand out 20-100 jobs per request, so a big company can
        # take a minute. Download in the background; the profile page shows the result.
        _refresh_in_background(board)
        return site, None
    summary = refresh_boards(boards=[board])
    board.refresh_from_db()
    if summary["failed"] and created:
        # The id looked right but the board can't be read; don't keep a broken board around.
        error = board.last_error
        board.delete()
        raise SiteNotSupported(f"Found a {found['ats']} board for that site, but couldn't read it ({error[:120]}).")
    return site, summary


PAGED_ATS = {"workday", "smartrecruiters"}


def _refresh_in_background(board):
    import threading

    from django.db import close_old_connections, connection

    from .refresh import refresh_boards

    def run():
        try:
            close_old_connections()
            refresh_boards(boards=[board])
        finally:
            connection.close()

    threading.Thread(target=run, name=f"board-{board.slug}", daemon=True).start()


def remove_company_site(site):
    """Remove a user's careers site. A board that only users added (not in companies.json)
    is switched off once nobody has it, which also hides its postings."""
    board = site.board
    site.delete()
    if board.careers_url and not board.user_sites.exists():
        board.is_active = False
        board.save(update_fields=["is_active"])
        board.postings.filter(is_active=True).update(is_active=False)
