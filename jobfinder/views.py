import heapq
import re
from datetime import timedelta
from functools import wraps
from urllib.parse import urlencode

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

from accounts.forms import SearchLocationForm
from accounts.models import LocationWeight

from . import fulltext, location, matching, scraper
from .forms import ApplicationForm, CompanySiteForm, JobSearchForm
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


HOME_JOB_COUNT = 5


def _cards(postings=None):
    """Postings with only what a job card shows: no long text."""
    postings = JobPosting.objects.all() if postings is None else postings
    return postings.select_related("employer").defer(
        "description", "raw_data", "match_terms", "skills", "employer__glassdoor_data", "employer__description")


@_page_caching
def home(request):
    """/ - the homepage: a search bar, job suggestions, and (when logged in)
    a count of the user's saved jobs by status.

    Suggestions: with a resume, the open postings that best match it (the same
    score the search page shows); without one, the newest open postings.
    """
    today = timezone.localdate()
    # Same postings and order as an empty search, so the match scores are the same too.
    open_jobs = (
        JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gte=today))
        .order_by(F("date_posted").desc(nulls_last=True), "title")
    )

    # The resume to match against: the primary one (Resume.Meta orders it first).
    resume = request.user.resumes.first() if request.user.is_authenticated else None
    if resume:
        ids = list(open_jobs.values_list("pk", flat=True))
        fits = matching.score_results(ids, resume) if ids else {}
        best = sorted(ids, key=lambda pk: -fits.score(pk))[:HOME_JOB_COUNT]  # ties stay newest-first
        found = _cards().in_bulk(best)
        jobs = [found[pk] for pk in best if pk in found]
        for job in jobs:
            job.fit = fits.get(job.pk)
    else:
        jobs = list(_cards(open_jobs)[:HOME_JOB_COUNT])

    return render(request, "jobfinder/home.html", {
        "jobs": jobs,
        "recommended": bool(resume),
        "resume": resume,
        "status_counts": _status_counts(request.user),
    })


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
            # Remote is its own filter, so locations that mention it are never suggested.
            values = [place for place in values if "remote" not in place.lower()]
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


PAGE_SIZE = 25
# A keyword search with fewer results than this also lists up to RELATED_LIMIT related postings.
RELATED_BELOW = 10
RELATED_LIMIT = 10


@_page_caching
def search_jobs(request):
    """/search/ - list active postings, filtered by keyword, location, type, date and deadline.

    Postings come from the database. Before querying it, this view makes sure the
    data is fresh (see jobfinder/scraper/ and JOB_DATA.md):
      - if company boards are older than BOARD_CACHE_HOURS, a background refresh starts;
      - if keyed job APIs are configured, the keywords are sent to them and the results saved.
    Both happen on background threads, as do Glassdoor lookups: this page shows what the
    database has now, and static/js/live-updates.js adds what arrives (see search_updates).

    A logged-in user's default location moves nearby postings up, as much as their
    location_weight says (jobfinder/location.py), unless the search box has a location.
    """
    resumes = list(request.user.resumes.all()) if request.user.is_authenticated else []
    form = JobSearchForm(request.GET or None, resumes=resumes)
    cleaned = form.cleaned_data if form.is_valid() else {}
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

    # Repeats of the same job (same title, company, and location/salary where listed)
    # point at one canonical posting via duplicate_of; only canonical ones are shown.
    active = JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True)
    jobs = active
    today = timezone.localdate()

    if cleaned.get("location"):
        jobs = jobs.filter(location__icontains=cleaned["location"])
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
    filtered = jobs  # every filter but the keywords: related postings come from these
    # The user's default location, when the search box doesn't name one.
    near = None if cleaned.get("location") else location.Nearby.for_user(request.user)
    if near:
        jobs = jobs.annotate(near=near.rank_expression())
    if q:
        # Every word must appear somewhere, so "robotics intern" finds "Robotics Software Intern".
        anywhere, in_title = fulltext.keyword_filters(q)
        jobs = jobs.filter(anywhere)

    default_sort = "match" if resume else "newest"
    sort = cleaned.get("sort") or default_sort
    if sort == "match" and not resume:
        sort = "newest"
    order = SORT_ORDERS.get(sort, SORT_ORDERS["newest"])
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
    if resume or q or (near and near.needs_every_id):
        # Scoring needs every result's id, and so does a keyword search (searching again for
        # COUNT(*) would run the full-text search twice) and moving nearby postings up by
        # places. Get the ordered ids once, which gives both the count and the order, then
        # load only this page's postings.
        if near:
            ranks = dict(jobs.values_list("pk", "near"))  # {id: how near}, in order
            ids = list(ranks)
        else:
            ids = list(jobs.values_list("pk", flat=True))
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
    page_obj = Paginator(ids, PAGE_SIZE).get_page(request.GET.get("page"))
    found = _cards().in_bulk(list(page_obj.object_list) + related)
    page_obj.object_list = [found[pk] for pk in page_obj.object_list if pk in found]
    related_jobs = [found[pk] for pk in related if pk in found]
    for job in [*page_obj, *related_jobs]:
        job.fit = fits.get(job.pk)
        job.near_label = near.label(near.rank(job.location)) if near else ""
    # What outside sites could add. The browser asks for it (see search_updates). Ratings
    # are cached per company for 30 days, keyword searches for 6 hours.
    updates = {}
    if q and scraper.keyword_search_due(q, cleaned.get("location", ""), keys=keys):
        updates.update(q=q, location=cleaned.get("location", ""))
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
            "near": near,
            "location_form": SearchLocationForm(instance=request.user) if request.user.is_authenticated else None,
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


@_page_caching
def job_detail(request, pk):
    """/jobs/<pk>/ - one posting, with a Save button."""
    job = get_object_or_404(JobPosting.objects.select_related("employer"), pk=pk)
    looking_up = bool(scraper.ratings_due([job.employer]))
    saved = (
        request.user.is_authenticated
        and Application.objects.filter(user=request.user, job=job).exists()
    )
    return render(request, "jobfinder/job_detail.html", {
        "job": job, "saved": saved, "comparison": _compare_to_resume(request.user, job),
        "looking_up": looking_up,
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
def user_information(request, site_form=None):
    """/profile/ - the logged-in user's basic information, default job location, resumes,
    and the company careers sites they've added."""
    return render(
        request,
        "jobfinder/user_information.html",
        {
            "location_form": SearchLocationForm(instance=request.user),
            "site_form": site_form or CompanySiteForm(),
            "company_sites": request.user.company_sites.select_related("board"),
            "resumes": request.user.resumes.all(),
        },
    )


@login_required
@require_POST
def update_search_location(request):
    """POST /profile/location/ - save the default job location and how much it counts.
    From the profile page or the search page; goes back to the page it came from."""
    form = SearchLocationForm(request.POST, instance=request.user)
    if form.is_valid():
        form.save()
        user = form.instance
        if not user.default_location:
            messages.success(request, "Default location removed. Search no longer favors any location.")
        elif user.location_weight == LocationWeight.OFF:
            messages.success(request, f"Saved {user.default_location}. It won't change your search results until you turn it back on.")
        else:
            messages.success(request, f"Saved. Search now favors jobs near {user.default_location}.")
    else:
        errors = [error for field_errors in form.errors.values() for error in field_errors]
        messages.error(request, "Couldn't save your location: " + " ".join(errors))
    return redirect(_next_page(request) or reverse("jobfinder:user_information") + "#search-location")


@login_required
@require_POST
def add_company_site(request):
    """POST /profile/sites/ - find the job board behind a careers site and pull its jobs."""
    form = CompanySiteForm(request.POST)
    if not form.is_valid():
        return user_information(request, site_form=form)
    try:
        site, summary = scraper.add_company_site(request.user, form.cleaned_data["url"])
    except scraper.SiteNotSupported as e:
        form.add_error("url", str(e))
        return user_information(request, site_form=form)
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
    return redirect("jobfinder:user_information")


@login_required
@require_POST
def remove_company_site(request, pk):
    """POST /profile/sites/<pk>/delete/ - stop following a careers site."""
    site = get_object_or_404(UserCompanySite, pk=pk, user=request.user)
    name = site.board.name
    scraper.remove_company_site(site)
    messages.success(request, f"Removed {name}.")
    return redirect("jobfinder:user_information")


@login_required
def tracker(request):
    """/tracker/ - the logged-in student's saved jobs."""
    applications = request.user.applications.select_related("job")
    return render(request, "jobfinder/tracker.html", {"applications": applications})


@login_required
def application_edit(request, pk):
    """/tracker/<pk>/edit/ - change status or notes."""
    application = get_object_or_404(Application, pk=pk, user=request.user)
    form = ApplicationForm(request.POST or None, instance=application)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Application updated.")
        return redirect("jobfinder:tracker")
    return render(
        request,
        "jobfinder/application_form.html",
        {"form": form, "application": application},
    )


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

