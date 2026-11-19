from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Case, F, IntegerField, Q, When
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import scraper
from .forms import ApiKeysForm, ApplicationForm, CompanySiteForm, JobSearchForm
from .models import Application, JobPosting, JobSearchSettings, UserCompanySite


def home(request):
    """/ - the homepage."""
    return render(request, "jobfinder/home.html")


# How each "Sort by" choice orders the results. Postings with no date go last.
SORT_ORDERS = {
    "newest": (F("date_posted").desc(nulls_last=True), "title"),
    "oldest": (F("date_posted").asc(nulls_last=True), "title"),
    "expiring": (F("expires_at").asc(nulls_last=True), "title"),
    "title": ("title",),
    "company": ("company", "title"),
    "rating": (F("employer__rating").desc(nulls_last=True), F("date_posted").desc(nulls_last=True)),
}


def _suggestions(values):
    """Sort values for autofill, dropping repeats that differ only by case."""
    unique = {}
    for value in values:
        unique.setdefault(value.lower(), value)
    return sorted(unique.values(), key=str.lower)


PAGE_SIZE = 25


def search_jobs(request):
    """/search/ - list active postings, filtered by keyword, location, type, date and deadline.

    Postings come from the database. Before querying it, this view makes sure the
    data is fresh (see jobfinder/scraper/ and JOB_DATA.md):
      - if company boards are older than BOARD_CACHE_HOURS, a background refresh starts;
      - if keyed job APIs are configured, the keywords are sent to them and the results saved.
    """
    form = JobSearchForm(request.GET or None)
    cleaned = form.cleaned_data if form.is_valid() else {}

    refreshing = scraper.refresh_in_background_if_stale()
    # Team-wide API keys, overridden by the user's own (entered on /profile/).
    keys = scraper.resolve_keys(request.user)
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

    sort = cleaned.get("sort") or "newest"
    order = SORT_ORDERS[sort]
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

    # How many filters are active, shown on the Filters button.
    filter_count = sum(
        1 for key in ("job_type", "level", "arrangement", "posted", "closing") if cleaned.get(key)
    )
    if sort != "newest":
        filter_count += 1

    # Autofill lists come only from postings still open in the database.
    # Remote is its own filter, so locations that mention it are never suggested.
    open_jobs = active.filter(Q(expires_at__isnull=True) | Q(expires_at__gte=today))
    title_options = _suggestions(
        open_jobs.order_by("title").values_list("title", flat=True).distinct()[:200]
    )
    found_locations = (
        open_jobs.exclude(location="")
        .order_by("location")
        .values_list("location", flat=True)
        .distinct()[:200]
    )
    location_options = [
        place for place in _suggestions(found_locations) if "remote" not in place.lower()
    ]

    # A keyword search has to scan every description, which is the slow part (~1.5 s).
    # Scan once for the ordered ids (gives both the count and the order), then load
    # only this page's postings, instead of scanning again for COUNT(*) and for the page.
    ids = list(jobs.values_list("pk", flat=True))
    page_obj = Paginator(ids, PAGE_SIZE).get_page(request.GET.get("page"))
    found = JobPosting.objects.select_related("employer").in_bulk(list(page_obj.object_list))
    page_obj.object_list = [found[pk] for pk in page_obj.object_list if pk in found]
    # Glassdoor ratings for the companies on this page (cached per company for 30 days).
    looked_up = scraper.ratings_for_results([job.employer for job in page_obj], keys)
    for job in page_obj:
        if job.employer_id in looked_up:
            job.employer = looked_up[job.employer_id]

    return render(
        request,
        "jobfinder/search_jobs.html",
        {
            "form": form,
            "page_obj": page_obj,
            "title_options": title_options,
            "location_options": location_options,
            "filter_count": filter_count,
            "refreshing": refreshing,
        },
    )


def job_detail(request, pk):
    """/jobs/<pk>/ - one posting, with a Save button."""
    job = get_object_or_404(JobPosting.objects.select_related("employer"), pk=pk)
    if job.employer:
        looked_up = scraper.ratings_for_results([job.employer], scraper.resolve_keys(request.user))
        job.employer = looked_up.get(job.employer_id, job.employer)
    saved = (
        request.user.is_authenticated
        and Application.objects.filter(user=request.user, job=job).exists()
    )
    return render(request, "jobfinder/job_detail.html", {"job": job, "saved": saved})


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
    return redirect("jobfinder:tracker")


@login_required
def user_information(request, keys_form=None, site_form=None):
    """/profile/ - the logged-in user's basic information, their own job-API keys,
    and the company careers sites they've added."""
    settings_row = JobSearchSettings.objects.filter(user=request.user).first()
    return render(
        request,
        "jobfinder/user_information.html",
        {
            "keys_form": keys_form or ApiKeysForm(instance=settings_row or JobSearchSettings(user=request.user)),
            "site_form": site_form or CompanySiteForm(),
            "company_sites": request.user.company_sites.select_related("board"),
            "team_sources": scraper.configured_keyword_sources(scraper.resolve_keys()),
        },
    )


@login_required
@require_POST
def save_api_keys(request):
    """POST /profile/api-keys/ - save the user's own API keys."""
    instance, _ = JobSearchSettings.objects.get_or_create(user=request.user)
    form = ApiKeysForm(request.POST, instance=instance)
    if not form.is_valid():
        return user_information(request, keys_form=form)
    form.save()
    if form.cleaned_data.get("clear_keys"):
        messages.success(request, "Your saved API keys were removed.")
    else:
        enabled = scraper.configured_keyword_sources(scraper.resolve_keys(request.user))
        messages.success(
            request,
            "API keys saved. Searches will also use: " + (", ".join(enabled) or "nothing yet") + ".",
        )
    return redirect("jobfinder:user_information")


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
        return redirect("jobfinder:tracker")
    return render(
        request, "jobfinder/application_confirm_delete.html", {"application": application}
    )

