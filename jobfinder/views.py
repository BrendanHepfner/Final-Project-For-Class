from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Case, F, IntegerField, Q, When
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import matching, scraper
from .forms import ApplicationForm, CompanySiteForm, JobSearchForm
from .models import Application, JobPosting, UserCompanySite


HOME_JOB_COUNT = 5


def home(request):
    """/ - the homepage: a search bar, job suggestions, and (when logged in)
    a count of the user's saved jobs by status.

    Suggestions: with a resume, the open postings that best match it (the same
    score the search page shows); without one, the newest open postings.
    """
    today = timezone.localdate()
    # Same postings and order as an empty search, so the match scores computed
    # here are the ones the search page reuses from the cache (and vice versa).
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
        best = sorted(ids, key=lambda pk: -fits[pk]["score"])[:HOME_JOB_COUNT]  # ties stay newest-first
        found = JobPosting.objects.in_bulk(best)
        jobs = [found[pk] for pk in best if pk in found]
        for job in jobs:
            job.fit = fits[job.pk]
    else:
        jobs = list(open_jobs[:HOME_JOB_COUNT])

    counts = {}
    if request.user.is_authenticated:
        for status in request.user.applications.values_list("status", flat=True):
            counts[status] = counts.get(status, 0) + 1
    return render(request, "jobfinder/home.html", {
        "jobs": jobs,
        "recommended": bool(resume),
        "resume": resume,
        "status_counts": [(label, counts.get(value, 0)) for value, label in Application.Status.choices],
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
SUGGESTION_LIMIT = 20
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


def search_suggestions(request):
    """/search/suggestions/?field=title&q=soft - autofill for the search boxes, as JSON.

    Separate from the search page so that page doesn't wait for it. Values that start
    with the typed text come first, then values that contain it.
    """
    field = request.GET.get("field")
    if field not in SUGGESTION_MIN_CHARS:
        return JsonResponse({"error": "field must be title or location"}, status=400)
    typed = request.GET.get("q", "").strip().lower()
    if len(typed) < SUGGESTION_MIN_CHARS[field]:
        return JsonResponse({"results": []})
    starts, contains = [], []
    for value in _all_suggestions(field):
        low = value.lower()
        if low.startswith(typed):
            starts.append(value)
            if len(starts) == SUGGESTION_LIMIT:
                break
        elif typed in low and len(contains) < SUGGESTION_LIMIT:
            contains.append(value)
    return JsonResponse({"results": (starts + contains)[:SUGGESTION_LIMIT]})


PAGE_SIZE = 25


def search_jobs(request):
    """/search/ - list active postings, filtered by keyword, location, type, date and deadline.

    Postings come from the database. Before querying it, this view makes sure the
    data is fresh (see jobfinder/scraper/ and JOB_DATA.md):
      - if company boards are older than BOARD_CACHE_HOURS, a background refresh starts;
      - if keyed job APIs are configured, the keywords are sent to them and the results saved.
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
    if q:
        scraper.search_keyword_sources(q, cleaned.get("location", ""), keys=keys)

    # Repeats of the same job (same title, company, and location/salary where listed)
    # point at one canonical posting via duplicate_of; only canonical ones are shown.
    active = JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True)
    jobs = active.select_related("employer")
    today = timezone.localdate()

    if q:
        # Every word must appear somewhere, so "robotics intern" finds "Robotics Software Intern".
        for word in q.split():
            jobs = jobs.filter(
                Q(title__icontains=word) | Q(company__icontains=word) | Q(description__icontains=word)
            )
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

    default_sort = "match" if resume else "newest"
    sort = cleaned.get("sort") or default_sort
    if sort == "match" and not resume:
        sort = "newest"
    order = SORT_ORDERS.get(sort, SORT_ORDERS["newest"])
    if q:
        # Postings with every keyword in the title come first, then the chosen sort.
        title_match = Q()
        for word in q.split():
            title_match &= Q(title__icontains=word)
        jobs = jobs.annotate(
            title_match=Case(When(title_match, then=1), default=0, output_field=IntegerField())
        )
        order = ("-title_match", *order)
    jobs = jobs.order_by(*order)

    # A keyword search has to scan every description, which is the slow part (~1.5 s).
    # Scan once for the ordered ids (gives both the count and the order), then load
    # only this page's postings, instead of scanning again for COUNT(*) and for the page.
    ids = list(jobs.values_list("pk", flat=True))

    # Pairing score of every result against the resume (jobfinder/matching/, same formula as
    # the prototype). Cached, so paging through results doesn't recompute it.
    fits = {}
    if resume and ids:
        levels = set(cleaned.get("level") or [])
        fits = matching.score_results(
            ids, resume, q or "", entry_level=bool(levels) and levels <= {"intern", "entry"},
        )
        if sort == "match":
            ids.sort(key=lambda pk: -fits[pk]["score"])  # stable: ties keep the newest-first order
    page_obj = Paginator(ids, PAGE_SIZE).get_page(request.GET.get("page"))
    found = JobPosting.objects.select_related("employer").in_bulk(list(page_obj.object_list))
    page_obj.object_list = [found[pk] for pk in page_obj.object_list if pk in found]
    # Glassdoor ratings for the companies on this page (cached per company for 30 days).
    looked_up = scraper.ratings_for_results([job.employer for job in page_obj], keys)
    for job in page_obj:
        if job.employer_id in looked_up:
            job.employer = looked_up[job.employer_id]
        job.fit = fits.get(job.pk)

    return render(
        request,
        "jobfinder/search_jobs.html",
        {
            "form": form,
            "page_obj": page_obj,
            "refreshing": refreshing,
            "resume": resume,
        },
    )


def job_detail(request, pk):
    """/jobs/<pk>/ - one posting, with a Save button."""
    job = get_object_or_404(JobPosting.objects.select_related("employer"), pk=pk)
    if job.employer:
        looked_up = scraper.ratings_for_results([job.employer], scraper.resolve_keys())
        job.employer = looked_up.get(job.employer_id, job.employer)
    saved = (
        request.user.is_authenticated
        and Application.objects.filter(user=request.user, job=job).exists()
    )
    return render(request, "jobfinder/job_detail.html", {
        "job": job, "saved": saved, "comparison": _compare_to_resume(request.user, job),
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
    _, created = Application.objects.get_or_create(user=request.user, job=job)
    if created:
        messages.success(request, f"{job.title} saved.")
    else:
        messages.info(request, "That job is already saved.")
    return redirect(_next_page(request) or "jobfinder:tracker")


def _next_page(request):
    """The page a quick-save/unsave button came from (its hidden "next" field), if it is
    on this site. Lets the bookmark buttons on job cards keep you where you were."""
    url = request.POST.get("next", "")
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return url
    return None


@login_required
def user_information(request, site_form=None):
    """/profile/ - the logged-in user's basic information, resumes, and the company
    careers sites they've added."""
    return render(
        request,
        "jobfinder/user_information.html",
        {
            "site_form": site_form or CompanySiteForm(),
            "company_sites": request.user.company_sites.select_related("board"),
            "resumes": request.user.resumes.all(),
        },
    )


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
        messages.success(request, "Removed from Saved Jobs.")
        return redirect(_next_page(request) or "jobfinder:tracker")
    return render(
        request, "jobfinder/application_confirm_delete.html", {"application": application}
    )

