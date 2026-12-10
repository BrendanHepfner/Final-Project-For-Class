import heapq
import re
from datetime import timedelta
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Case, F, IntegerField, Q, When
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers, patch_cache_control, patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.forms import ProfileForm
from accounts.models import LocationWeight

from . import fulltext, geo, location, matching, scraper

from .forms import DEFAULT_RADIUS, CompanySiteForm, HomeLocationForm, JobSearchForm
from .models import Application, Company, JobPosting, UserCompanySite


PREFETCH_SECONDS = 30


def _page_caching(view):
    """Pages are never cached (they show what the user saved), except a job page that
    static/js/prefetch.js loads ahead of time: the browser may use that for a moment."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        if request.headers.get("X-Purpose") == "prefetch":
            patch_cache_control(response, private=True, max_age=PREFETCH_SECONDS)
        else:
            add_never_cache_headers(response)
        patch_vary_headers(response, ["Cookie"])
        return response
    return wrapper


HOME_INTRO = (
    "A job search tool for students. Find openings, check how they fit your resume, "
    "and keep track of where you've applied."
)
HOME_MISSION = (
    "To make job searching simpler for students: one place to find openings, "
    "see where you fit, and keep track of every application."
)
# "What you can do here": (title, text)
HOME_FEATURES = [
    ("Search in one place",
     "Openings from many company job boards, with filters for internships, remote work and deadlines."),
    ("See how you match",
     "Upload your resume and each job shows which of its skills you have and which you're missing."),
    ("Keep track",
     "Save jobs and mark where each application stands."),
]
HOME_FAQ_PREVIEW = 3  # how many questions show before "Show all"
# Homepage FAQ: (question, answer). {hours} and {megabytes} are filled in from settings.
HOME_FAQ = [
    ("Do I need an account?",
     "No, you can search without one. An account lets you save jobs, upload a resume and track your applications."),
    ("Is it free?",
     "Yes. UM Job Helper is a student project, and there's nothing to pay for."),
    ("Where do the jobs come from?",
     "Mostly from companies' own job boards. The apply button takes you to the original posting."),
    ("How often are the jobs updated?",
     "When you search, the app looks for new postings in the background if its last check was more than "
     "{hours} hours ago."),
    ("How does the match score work?",
     "It looks at how well your resume fits the posting, how well the title matches your search, and the pay. "
     "Click a job in your search results to see your score and which of its skills you have."),
    ("What kind of resume can I upload?",
     "A PDF, Word (DOCX) or plain text file, up to {megabytes} MB."),
    ("Can I fix skills the app got wrong?",
     "Yes. Click a skill on a job to add or remove it, or edit your skills on your resume's page."),
    ("Who can see my resume?",
     "Only you. It's read on this server to work out your matches and isn't sent anywhere else."),
    ("How do I keep track of my applications?",
     "Save a job, then open Saved Jobs and use Update Status to mark it Applied, Interview, Offer or Rejected."),
    ("What if a company I want isn't listed?",
     "Paste its careers page under Company sites in Settings. This works for sites run by Greenhouse, Lever, Ashby, "
     "Workday and SmartRecruiters."),
]
# The people listed on the Contact page. Thomas's email is the main contact; add the
# others' emails between the quotes when you have them (a blank one is simply not shown).
CONTACT_EMAIL = "butcherthomas06@gmail.com"
TEAM = [
    {"name": "Thomas Butcher", "email": CONTACT_EMAIL},
    {"name": "Brendan Hepfner", "email": ""},
    {"name": "Jace O'Reagan", "email": "jaceoreagan@gmail.com"},
    {"name": "Benjamin Barlog", "email": ""},
]


def _cards(postings=None):
    """Postings with only what a job card shows: no long text."""
    postings = JobPosting.objects.all() if postings is None else postings
    return postings.select_related("employer").defer(
        "description", "raw_data", "match_terms", "skills", "employer__glassdoor_data", "employer__description")


@_page_caching
def home(request):
    """/ - the homepage: introduction, mission statement, what you can do, FAQ.
    No job listings. Only the first few questions show unless the address has ?faq=all.

    The greeting and the buttons depend on whether someone is logged in.
    """
    search = {"label": "Search jobs", "url": reverse("jobfinder:search_jobs")}
    if request.user.is_authenticated:
        heading = f"Welcome back, {request.user.first_name or request.user.username}"
        saved = {"label": "Saved jobs", "url": reverse("jobfinder:tracker")}
        buttons = [search, saved]
    else:
        heading = "Welcome to UM Job Helper"
        buttons = [search, {"label": "Sign up", "url": reverse("signup")}]

    faq = _faq()
    show_all = request.GET.get("faq") == "all"
    home_url = reverse("jobfinder:home")
    if show_all:
        faq_toggle = {"label": "Show fewer questions", "url": f"{home_url}#faq"}
    else:
        faq_toggle = {"label": f"Show all {len(faq)} questions", "url": f"{home_url}?faq=all#faq"}

    return render(request, "jobfinder/home.html", {
        "heading": heading,
        "intro": HOME_INTRO,
        "mission": HOME_MISSION,
        "features": HOME_FEATURES,
        "faq": faq if show_all else faq[:HOME_FAQ_PREVIEW],
        "faq_toggle": faq_toggle,
        "buttons": _banner_buttons(buttons),
    })


def _faq():
    values = {
        "hours": settings.JOB_FETCH.get("BOARD_CACHE_HOURS", 6),
        "megabytes": settings.RESUME_MAX_BYTES // (1024 * 1024),
    }
    return [(question, answer.format(**values)) for question, answer in HOME_FAQ]


def contact(request):
    """/contact/ - who made the site, how to reach them, and a link to the code."""
    return render(request, "jobfinder/contact.html", {"contact_email": CONTACT_EMAIL, "team": TEAM})


def _banner_buttons(buttons):
    """Buttons on a maroon banner: the first is solid white, the rest are outlined."""
    return [{**button, "style": "btn-light" if i == 0 else "btn-outline-light"} for i, button in enumerate(buttons)]


# How each "Sort by" choice orders the results. Postings with no date go last.
SORT_ORDERS = {
    "newest": (F("date_posted").desc(nulls_last=True), "title"),
    "oldest": (F("date_posted").asc(nulls_last=True), "title"),
    "expiring": (F("expires_at").asc(nulls_last=True), "title"),
    "title": ("title",),
    "company": ("company", "title"),
    "rating": (F("employer__rating").desc(nulls_last=True), F("date_posted").desc(nulls_last=True)),
    # Highest pay first, by the top of the range (or the only figure listed).
    # Postings with no salary go last.
    "salary": (
        Coalesce("salary_max", "salary_min").desc(nulls_last=True),
        F("date_posted").desc(nulls_last=True),
    ),
}


def _suggestions(values):
    """Sort values for autofill, dropping repeats that differ only by case."""
    unique = {}
    for value in values:
        unique.setdefault(value.lower(), value)
    return sorted(unique.values(), key=str.lower)


SUGGESTION_CACHE_SECONDS = 600
# Autofill field -> most suggestions shown at once.
SUGGESTION_LIMIT = {"title": 10, "location": 20}
# Autofill field -> fewest characters typed before anything is suggested.
SUGGESTION_MIN_CHARS = {"title": 2, "location": 3}


def _all_suggestions(field):
    """Every title or location on a posting still open in the database (cached)."""
    today = timezone.localdate()
    key = f"jobfinder:suggestions:{field}:{today}"
    values = cache.get(key)
    if values is None:
        values = _suggestions(
            JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True)
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gte=today))
            .exclude(**{field: ""})
            .order_by()
            .values_list(field, flat=True)
            .distinct()
        )
        if field == "location":
            # A posting can list many places ("Austin, TX; Denver, CO"): suggest them one at a
            # time. Remote is its own filter, so places that mention it are never suggested.
            places = (place.strip() for value in values for place in re.split(r"[;|]", value))
            values = _suggestions(p for p in places if p and len(p) <= 60 and "remote" not in p.lower())
        cache.set(key, values, SUGGESTION_CACHE_SECONDS)
    return values


_WORD_RE = re.compile(r"[a-z0-9+#]+")


def _closeness(value, typed, words):
    """Sort key for a suggestion (smaller = closer), or None when it doesn't match.

    It matches when every typed word appears in it, like the search itself (search_jobs
    checks each word separately), so "software intern" finds "Software Engineering Intern".
    Closest first: starts with the typed text, then contains it as typed, then more typed
    words that begin a word, then shorter, then A-Z.
    """
    low = value.lower()
    if not all(word in low for word in words):
        return None
    value_words = _WORD_RE.findall(low)
    word_starts = sum(1 for word in words if any(w.startswith(word) for w in value_words))
    return (not low.startswith(typed), typed not in low, -word_starts, len(low), low)


def search_suggestions(request):
    """/search/suggestions/?field=title&q=soft eng - autofill for the search boxes, as JSON.

    Separate from the search page so that page doesn't wait for it. Returns the closest
    matches first (see _closeness), at most SUGGESTION_LIMIT[field] of them.
    """
    field = request.GET.get("field")
    if field not in SUGGESTION_MIN_CHARS:
        return JsonResponse({"error": "field must be title or location"}, status=400)
    typed = " ".join(request.GET.get("q", "").lower().split())
    if len(typed) < SUGGESTION_MIN_CHARS[field]:
        return JsonResponse({"results": []})
    words = typed.split()
    scored = (
        (key, value)
        for value in _all_suggestions(field)
        if (key := _closeness(value, typed, words)) is not None
    )
    closest = heapq.nsmallest(SUGGESTION_LIMIT[field], scored, key=lambda pair: pair[0])
    return JsonResponse({"results": [value for _, value in closest]})


def _near_filter(jobs_with_any_location, typed, place, radius, include_remote):
    """The filter for a location search: jobs near a city, or in a state.

    Remote jobs are left out unless "Remote" is ticked under Filters (include_remote);
    then all of them are included, wherever they're listed.

    Anything that isn't a city or state we know ("Europe", half a word) is matched as text.
    Returns None when nothing should be filtered out ("Any distance").
    """
    if place is None:
        # Two or three letters ("UK") must be a whole word, or they match inside other words.
        if len(typed) <= 3:
            return Q(location__iregex=rf"\b{re.escape(typed)}\b")
        return Q(location__icontains=typed)
    if place.is_city and radius == "any":
        return None
    spellings = jobs_with_any_location.order_by().values_list("location", flat=True).distinct()
    if place.is_city:
        limit = int(radius)
        near = [s for s in spellings if (miles := geo.distance(place, s)) is not None and miles <= limit]
    else:
        near = [s for s in spellings if geo.in_state(place.state, s)]
    nearby = Q(location__in=near)
    # "City, ST" is exact enough to also match as text. A state is not: "MT" is in "Comté".
    if place.is_city and "," in typed:
        nearby |= Q(location__icontains=typed)
    remote = Q(work_arrangement=JobPosting.WorkArrangement.REMOTE)
    nearby &= ~remote
    return nearby | remote if include_remote else nearby


def _closest_first(jobs, place):
    """The ids of `jobs`, nearest first, then remote jobs, then ones we can't place.

    Ties keep the order `jobs` already has.
    """
    def key(row):
        _, location, arrangement = row
        miles = geo.distance(place, location)
        if miles is not None:
            return (0, round(miles))
        return (1, 0) if arrangement == JobPosting.WorkArrangement.REMOTE else (2, 0)

    return [row[0] for row in sorted(jobs.values_list("pk", "location", "work_arrangement"), key=key)]


PAGE_SIZE = 25
# "Show more jobs" adds PAGE_SIZE at a time (?show=2 is the first two pages' worth), up to this.
MAX_SHOW = 40
# A keyword search with fewer results than this also lists up to RELATED_LIMIT related postings.
RELATED_BELOW = 10
RELATED_LIMIT = 10


def _read_search(request):
    """The search in the address: (the user's resumes, the form, its cleaned values)."""
    resumes = list(request.user.resumes.all()) if request.user.is_authenticated else []
    # With a home location saved, a search that doesn't mention a location starts there.
    data = request.GET
    home_location = getattr(request.user, "home_location", "")
    if home_location and "location" not in request.GET:
        data = request.GET.copy()
        data["location"] = home_location
        data.setdefault("radius", request.user.search_radius or DEFAULT_RADIUS)
    # The same for default filters, when this is a new search (nothing chosen in the address).
    if request.user.is_authenticated and set(request.GET) <= {"show", "page"}:
        defaults = {"job_type": request.user.default_job_types,
                    "arrangement": request.user.default_arrangements}
        if any(defaults.values()):
            data = data.copy()
            for name, values in defaults.items():
                data.setlist(name, values)
    # A search opened from a link may not say how far: use the usual distance, and show it
    # (left blank, the menu would show its first choice instead).
    if data and not data.get("radius"):
        data = data.copy()
        data["radius"] = DEFAULT_RADIUS
    form = JobSearchForm(data or None, resumes=resumes)
    return resumes, form, form.cleaned_data if form.is_valid() else {}


def _filter_jobs(cleaned):
    """The postings matching the keywords, location and filters (not yet sorted).

    Returns a dict:
        jobs           the matching postings
        filtered       the same without the keywords (related postings come from these)
        in_title       filter for "every keyword is in the title" (None without keywords)
        typed, place   the location text, and the city or state it means
        location_note  e.g. "within 50 miles of Missoula, MT"
    """
    # Repeats of the same job (same title, company, and location/salary where listed)
    # point at one canonical posting via duplicate_of; only canonical ones are shown.
    active = JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True)
    jobs = active
    today = timezone.localdate()

    typed = (cleaned.get("location") or "").strip()
    place = geo.find(typed) if typed else None
    radius = cleaned.get("radius") or DEFAULT_RADIUS
    location_note = ""
    if typed:
        include_remote = JobPosting.WorkArrangement.REMOTE in (cleaned.get("arrangement") or [])
        near = _near_filter(active, typed, place, radius, include_remote)
        if near is not None:
            jobs = jobs.filter(near)
            if place and place.is_city:
                location_note = f"within {radius} miles of {typed}"
            elif place:
                location_note = f"in {geo.STATE_NAMES[place.state]}"
            if place and include_remote:
                location_note += ", plus remote jobs"
    if cleaned.get("arrangement"):
        jobs = jobs.filter(work_arrangement__in=cleaned["arrangement"])
    if cleaned.get("job_type"):
        jobs = jobs.filter(job_type__in=cleaned["job_type"])
    if cleaned.get("level"):
        jobs = jobs.filter(experience_level__in=cleaned["level"])
    if cleaned.get("posted"):
        jobs = jobs.filter(date_posted__gte=today - timedelta(days=int(cleaned["posted"])))

    # Expired postings never show up in search.
    jobs = jobs.filter(Q(expires_at__isnull=True) | Q(expires_at__gte=today))
    closing = cleaned.get("closing")
    if closing == "none":
        jobs = jobs.filter(expires_at__isnull=True)
    elif closing:
        jobs = jobs.filter(expires_at__lte=today + timedelta(days=int(closing)))
    filtered = jobs  # every filter but the keywords
    in_title = None
    if cleaned.get("q"):
        # Every word must appear somewhere, so "robotics intern" finds "Robotics Software Intern".
        anywhere, in_title = fulltext.keyword_filters(cleaned["q"])
        jobs = jobs.filter(anywhere)
    return {"jobs": jobs, "filtered": filtered, "in_title": in_title,
            "typed": typed, "place": place, "location_note": location_note}


def _nearby_first(user, cleaned, place):
    """How to move nearby postings up (jobfinder/location.py), or None to leave the order.

    That is when the search isn't limited to a distance: the location box is empty (the
    user's home location is used), or it names a city and the distance is "Any".
    """
    if not user.is_authenticated or user.location_weight == LocationWeight.OFF:
        return None
    typed = (cleaned.get("location") or "").strip()
    if not typed:
        return location.Nearby.for_user(user)
    if place and place.is_city and cleaned.get("radius") == "any":
        return location.Nearby(typed, user.location_weight)
    return None


def _count_label(total):
    return f"Show {total:,} job{'' if total == 1 else 's'}"


def search_count(request):
    """/search/count/?q=&location=... - the number for the button under Filters, as JSON,
    while the search is still being typed (static/js/search-results.js)."""
    _, _, cleaned = _read_search(request)
    return JsonResponse({"label": _count_label(_filter_jobs(cleaned)["jobs"].count())})


@_page_caching
def search_jobs(request):
    """/search/ - list active postings, filtered by keyword, location, type, date and deadline.

    Postings come from the database. Before querying it, this view makes sure the
    data is fresh (see jobfinder/scraper/ and JOB_DATA.md):
      - if company boards are older than BOARD_CACHE_HOURS, a background refresh starts;
      - if keyed job APIs are configured, the keywords are sent to them and the results saved.
    Both happen on background threads, as do Glassdoor lookups: this page shows what the
    database has now, and static/js/live-updates.js adds what arrives (see search_updates).

    With "Any" distance, a logged-in user's nearby postings move up, as much as their
    location_weight says (_nearby_first).
    """
    resumes, form, cleaned = _read_search(request)
    # The resume to score results against: the one picked in the form, else the primary.
    # "None" turns matching off, so the page looks as it does without a resume.
    if cleaned.get("resume") == JobSearchForm.NO_RESUME:
        resume = None
    else:
        resume = next((r for r in resumes if str(r.pk) == str(cleaned.get("resume"))),
                      resumes[0] if resumes else None)

    refreshing = scraper.refresh_in_background_if_stale()
    # API keys from the server's environment (see JOB_DATA.md).
    keys = scraper.resolve_keys()
    q = cleaned.get("q")

    found_jobs = _filter_jobs(cleaned)
    jobs, filtered, in_title = found_jobs["jobs"], found_jobs["filtered"], found_jobs["in_title"]
    typed, place, location_note = found_jobs["typed"], found_jobs["place"], found_jobs["location_note"]

    default_sort = "match" if resume else "newest"
    sort = cleaned.get("sort") or default_sort
    if sort == "match" and not resume:
        sort = "newest"
    # "Closest first" needs a city to measure from.
    by_distance = sort == "closest" and bool(place and place.is_city)
    order = SORT_ORDERS.get(sort, SORT_ORDERS["newest"])
    near = None if by_distance else _nearby_first(request.user, cleaned, place)
    if near:
        jobs = jobs.annotate(near=near.rank_expression())
    if q:
        # Postings with every keyword in the title come first, then the chosen sort.
        jobs = jobs.annotate(
            title_match=Case(When(in_title, then=1), default=0, output_field=IntegerField())
        )
        order = ("-title_match", *order)
    if near and near.weight == LocationWeight.HIGH:
        order = ("-near", *order)  # location is the top priority, before keyword matches
    jobs = jobs.order_by(*order)

    # Pairing score of every result against the resume (jobfinder/matching/, same formula as
    # the prototype). Fast (an in-memory index), so every page computes it again.
    fits, related, ranks = {}, [], {}
    if resume or q or by_distance or (near and near.needs_every_id):
        # Scoring needs every result's id, and so does a keyword search (searching again for
        # COUNT(*) would run the full-text search twice) and moving nearby postings up by
        # places. Get the ordered ids once, which gives both the count and the order, then
        # load only this page's postings.
        if near:
            ranks = dict(jobs.values_list("pk", "near"))  # {id: how near}, in order
            ids = list(ranks)
        else:
            ids = _closest_first(jobs, place) if by_distance else list(jobs.values_list("pk", flat=True))
        if q and len(ids) < RELATED_BELOW:
            # Few postings have every word: also list ones about the same kind of work in other
            # words ("teach kids" -> "Elementary School Teacher"). Needs the semantic model.
            related = matching.related(q, filtered, exclude=ids, limit=RELATED_LIMIT)
        if resume and (ids or related):
            levels = set(cleaned.get("level") or [])
            fits = matching.score_results(
                ids + related, resume, q or "", entry_level=bool(levels) and levels <= {"intern", "entry"},
            )
            if sort == "match":
                if near:  # a nearby posting counts as a few points better ("low"/"medium")
                    ids.sort(key=lambda pk: -(fits.score(pk) + near.match_bonus(ranks[pk])))
                else:
                    ids.sort(key=lambda pk: -fits.score(pk))  # stable: ties keep the newest-first order
        if near:
            ids = near.reorder(ids, ranks, by_match=sort == "match")
    else:
        # Nothing to score: COUNT(*) and one page of ids, both from the "search_listing" index
        # (see JobPosting.Meta), are much faster than reading all ~80k ids.
        ids = jobs.values_list("pk", flat=True)
    show = request.GET.get("show", "")
    show = min(int(show), MAX_SHOW) if show.isascii() and show.isdigit() and 0 < len(show) < 5 else 0
    if show:
        page_obj = Paginator(ids, PAGE_SIZE * show).get_page(1)
    else:
        page_obj = Paginator(ids, PAGE_SIZE).get_page(request.GET.get("page"))
    total = page_obj.paginator.count
    # The "Show more jobs" button: the same search with one more page's worth on screen.
    shown = show or page_obj.number
    show_more_url = ""
    if page_obj.has_next() and shown < MAX_SHOW:
        more = request.GET.copy()
        more.pop("page", None)
        more["show"] = shown + 1
        show_more_url = f"?{more.urlencode()}"
    found = _cards().in_bulk(list(page_obj.object_list) + related)
    page_obj.object_list = [found[pk] for pk in page_obj.object_list if pk in found]
    related_jobs = [found[pk] for pk in related if pk in found]
    for job in [*page_obj, *related_jobs]:
        job.fit = fits.get(job.pk)
        job.near_label = near.label(near.rank(job.location)) if near else ""
        job.panel_url = reverse("jobfinder:job_panel", args=[job.pk])
        if typed:
            job.panel_url += f"?{urlencode({'location': typed})}"
    # What outside sites could add. The browser asks for it (see search_updates). Ratings
    # are cached per company for 30 days, keyword searches for 6 hours.
    updates = {}
    if q and scraper.keyword_search_due(q, typed, keys=keys):
        updates.update(q=q, location=typed)
    rating_ids = scraper.ratings_due([job.employer for job in [*page_obj, *related_jobs]], keys)
    if rating_ids:
        updates["company"] = rating_ids
    if refreshing:  # the page offers the new postings when the refresh is done
        updates["refresh"] = 1

    return render(
        request,
        "jobfinder/search_jobs.html",
        {
            "form": form,
            "page_obj": page_obj,
            "related_jobs": related_jobs,
            "refreshing": refreshing,
            "resume": resume,
            "location_note": location_note,
            "near": near,
            "total": total,
            # The button at the bottom of the filters says how many jobs there are.
            "apply_label": _count_label(total),
            "showing_label": f"Showing {len(page_obj):,} of {total:,}",
            "show_more_url": show_more_url,
            "searching": "q" in updates,
            # Where live-updates.js asks for what is still being fetched ("" = nothing is).
            "updates_url": updates and f"{reverse('jobfinder:search_updates')}?{urlencode(updates, doseq=True)}",
        },
    )


def search_updates(request):
    """/search/updates/?q=&location=&company=1&company=2&refresh=1 - what background lookups
    found, as JSON. With start=1 (a page's first request) it starts the ones that are due.

        running     some lookup isn't finished, so ask again
        added       the keyword search finished and saved new postings
        ratings     {company id: HTML} for the companies that have a rating by now
        refreshing  (refresh=1) the job-board refresh is still downloading
        refreshed   (refresh=1) it has finished, so the page can show the new postings
        postings    (refresh=1) open postings in the database so far
    """
    ids = [int(pk) for pk in request.GET.getlist("company")[:PAGE_SIZE] if pk.isascii() and pk.isdigit() and len(pk) < 16]
    if request.GET.get("start"):
        keys = scraper.resolve_keys()
        if request.GET.get("q"):
            scraper.start_keyword_search(request.GET["q"], request.GET.get("location", ""), keys=keys)
        scraper.start_ratings(ids, keys)
    pending = scraper.ratings_running(ids)
    search = {"running": False, "added": False}
    if request.GET.get("q"):
        search = scraper.keyword_search_status(request.GET["q"], request.GET.get("location", ""))
    done = Company.objects.filter(pk__in=ids, rating__isnull=False)  # each one as soon as it is saved
    watching_refresh = bool(request.GET.get("refresh"))
    refreshing = watching_refresh and scraper.is_refreshing()
    data = {
        "searching": search["running"],
        "running": search["running"] or bool(pending) or refreshing,
        "added": search["added"] and not search["running"],
        "ratings": {c.pk: render_to_string("jobfinder/_rating.html", {"company": c}) for c in done},
    }
    if watching_refresh:
        # The refresh saves one board at a time, so the count climbs while it runs.
        data.update(refreshing=refreshing, refreshed=not refreshing, postings=JobPosting.objects.filter(
            is_active=True, duplicate_of__isnull=True).count())
    response = JsonResponse(data)
    response["Cache-Control"] = "no-store"
    return response


def company_card(request, pk):
    """/jobs/<pk>/company/ - the job page's company card, as JSON, once its Glassdoor lookup is
    done. With start=1 (a page's first request) it starts the lookup if it is due."""
    job = get_object_or_404(JobPosting.objects.select_related("employer"), pk=pk)
    if request.GET.get("start") and job.employer_id:
        scraper.start_ratings([job.employer_id])
        job.employer.refresh_from_db()
    running = bool(job.employer_id and scraper.ratings_running([job.employer_id]))
    html = "" if running else render_to_string("jobfinder/_company_card.html", {"company": job.employer})
    response = JsonResponse({"running": running, "html": html})
    response["Cache-Control"] = "no-store"
    return response


def _panel_job(pk, place):
    """A posting with everything the details panel shows, including how far away it is."""
    job = get_object_or_404(JobPosting.objects.select_related("employer"), pk=pk)
    miles = geo.distance(place, job.location) if place else None
    job.distance_label = geo.distance_label(miles) if miles is not None else ""
    return job


def job_panel(request, pk):
    """/jobs/<pk>/panel/?location= - the details panel for one search result, as a piece of
    HTML (static/js/job-panel.js asks for it when a card is clicked)."""
    typed = request.GET.get("location", "").strip()
    job = _panel_job(pk, geo.find(typed) if typed else None)
    response = render(request, "jobfinder/_job_panel.html", {"job": job, "next_url": job.get_absolute_url()})
    response["Cache-Control"] = "no-store"
    return response


@_page_caching
def job_detail(request, pk):
    """/jobs/<pk>/ - one posting, with a Save button.

    Saved Jobs links here with ?from=saved, so the back link returns there.
    """
    job = get_object_or_404(JobPosting.objects.select_related("employer"), pk=pk)
    looking_up = bool(scraper.ratings_due([job.employer]))
    saved = (
        request.user.is_authenticated
        and Application.objects.filter(user=request.user, job=job).exists()
    )
    from_saved = request.GET.get("from") == "saved"
    if from_saved:
        back = {"label": "Back to saved jobs", "url": reverse("jobfinder:tracker")}
    else:
        back = {"label": "Back to search", "url": reverse("jobfinder:search_jobs")}
    return render(request, "jobfinder/job_detail.html", {
        "job": job, "saved": saved, "comparison": _compare_to_resume(request.user, job),
        "looking_up": looking_up, "back": back, "from_saved": from_saved,
    })


def _compare_to_resume(user, job):
    """Skills / years / degree of the posting next to the user's primary resume."""
    from documents.services import primary_resume

    resume = primary_resume(user)
    if resume is None:
        return None
    if job.skills is None:
        job.skills, _ = matching.compute(job.title, job.description)
    have = matching.resume_skills(resume)
    wanted = set(job.skills)
    rank = {"": 0, "associate": 1, "bachelor": 2, "master": 3, "phd": 4}
    return {
        "resume": resume,
        "matched": sorted(wanted & have),
        "missing": sorted(wanted - have),
        "years_short": (job.min_years_experience is not None
                        and job.min_years_experience > resume.total_yoe + 1),
        "degree_short": bool(job.degree_required and job.degree
                             and rank.get(job.degree, 0) > rank.get(resume.degree, 0)),
    }


@login_required
@require_POST
def save_job(request, pk):
    """POST /jobs/<pk>/save/ - add a posting to Saved Jobs."""
    job = get_object_or_404(JobPosting, pk=pk)
    application, created = Application.objects.get_or_create(user=request.user, job=job)
    if _wants_json(request):
        return _save_json(request, job, application.pk)
    if created:
        messages.success(request, f"{job.title} saved.")
    else:
        messages.info(request, "That job is already saved.")
    return redirect(_next_page(request) or "jobfinder:tracker")


def _wants_json(request):
    return "application/json" in request.headers.get("Accept", "")


def _save_json(request, job, application_id):
    """Answer to static/js/save-jobs.js: the HTML that replaces the form, and the user's
    saved jobs by status."""
    on_job_page = request.POST.get("view") == "page"
    html = render_to_string(
        "jobfinder/_save_area.html" if on_job_page else "jobfinder/_save_button.html",
        {"job": job, "saved": {job.pk: application_id} if application_id else {}, "next_url": _next_page(request) or ""},
        request=request,
    )
    return JsonResponse({"saved": bool(application_id), "html": html, "counts": dict(_status_counts(request.user))})


def _status_counts(user):
    """[(status label, number of the user's saved jobs)]"""
    counts = {}
    if user.is_authenticated:
        for status in user.applications.values_list("status", flat=True):
            counts[status] = counts.get(status, 0) + 1
    return [(label, counts.get(value, 0)) for value, label in Application.Status.choices]


def _next_page(request):
    """The page a quick-save/unsave button came from (its hidden "next" field), if it is
    on this site. Lets the bookmark buttons on job cards keep you where you were."""
    url = request.POST.get("next", "")
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return url
    return None


@login_required
def user_information(request, profile_form=None):
    """/profile/ - the logged-in user's name and email, and their resumes.
    (Home location, company sites and the rest are on the Settings page.)"""
    return render(
        request,
        "jobfinder/user_information.html",
        {
            "profile_form": profile_form or ProfileForm(instance=request.user),
            "editing": profile_form is not None,
            "resumes": request.user.resumes.all(),
        },
    )


def _settings(request, section, **forms):
    """The Settings page with one section open (and any form errors)."""
    from accounts.views import settings_page

    return settings_page(request, open_section=section, **forms)


def _to_settings(section):
    return redirect(f"{reverse('settings')}?open={section}")


@login_required
@require_POST
def save_home_location(request):
    """POST /profile/location/ - where this user's job searches start. Blank turns it off."""
    form = HomeLocationForm(request.POST)
    if not form.is_valid():
        return _settings(request, "location", location_form=form)
    request.user.home_location = form.cleaned_data["home_location"]
    request.user.search_radius = form.cleaned_data["search_radius"] or DEFAULT_RADIUS
    request.user.location_weight = form.cleaned_data["location_weight"] or request.user.location_weight
    request.user.save(update_fields=["home_location", "search_radius", "location_weight"])
    if request.user.home_location:
        messages.success(request, f"Saved. Job searches now start near {request.user.home_location}.")
    else:
        messages.success(request, "Home location removed.")
    return _to_settings("location")


@login_required
@require_POST
def add_company_site(request):
    """POST /profile/sites/ - find the job board behind a careers site and pull its jobs."""
    form = CompanySiteForm(request.POST)
    if not form.is_valid():
        return _settings(request, "sites", site_form=form)
    try:
        site, summary = scraper.add_company_site(request.user, form.cleaned_data["url"])
    except scraper.SiteNotSupported as e:
        form.add_error("url", str(e))
        return _settings(request, "sites", site_form=form)
    board = site.board
    if summary is None:  # big paged board, downloading in the background
        messages.success(
            request,
            f"Added {board.name} ({board.get_ats_display()}). Its postings are downloading "
            f"and will show up in search within a minute or two.",
        )
    else:
        messages.success(
            request,
            f"Added {board.name} ({board.get_ats_display()}): {board.job_count} open "
            f"posting{'s' if board.job_count != 1 else ''} now in search.",
        )
    return _to_settings("sites")


@login_required
@require_POST
def remove_company_site(request, pk):
    """POST /profile/sites/<pk>/delete/ - stop following a careers site."""
    site = get_object_or_404(UserCompanySite, pk=pk, user=request.user)
    name = site.board.name
    scraper.remove_company_site(site)
    messages.success(request, f"Removed {name}.")
    return _to_settings("sites")


@login_required
def tracker(request):
    """/tracker/ - the logged-in student's saved jobs."""
    applications = request.user.applications.select_related("job")
    return render(request, "jobfinder/tracker.html", {
        "applications": applications, "statuses": Application.Status.choices,
    })


@login_required
@require_POST
def application_status(request, pk):
    """POST /tracker/<pk>/status/ - the "Update Status" menu on Saved Jobs."""
    application = get_object_or_404(Application, pk=pk, user=request.user)
    status = request.POST.get("status", "")
    if status in Application.Status.values:
        application.status = status
        application.save(update_fields=["status"])
        messages.success(request, f"{application.job.title} marked as {application.get_status_display()}.")
    return redirect("jobfinder:tracker")


@login_required
def application_delete(request, pk):
    """/tracker/<pk>/delete/ - confirm, then remove from Saved Jobs."""
    application = get_object_or_404(Application, pk=pk, user=request.user)
    if request.method == "POST":
        application.delete()
        if _wants_json(request):
            return _save_json(request, application.job, None)
        messages.success(request, "Removed from Saved Jobs.")
        return redirect(_next_page(request) or "jobfinder:tracker")
    return render(
        request, "jobfinder/application_confirm_delete.html", {"application": application}
    )

