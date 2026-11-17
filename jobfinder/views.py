from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import ApplicationForm, JobSearchForm
from .models import Application, JobPosting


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
}


def _suggestions(values):
    """Sort values for autofill, dropping repeats that differ only by case."""
    unique = {}
    for value in values:
        unique.setdefault(value.lower(), value)
    return sorted(unique.values(), key=str.lower)


def search_jobs(request):
    """/search/ - list active postings, filtered by keyword, location, type, date and deadline."""
    form = JobSearchForm(request.GET or None)
    active = JobPosting.objects.filter(is_active=True)
    jobs = active

    today = timezone.localdate()
    cleaned = form.cleaned_data if form.is_valid() else {}

    q = cleaned.get("q")
    if q:
        jobs = jobs.filter(
            Q(title__icontains=q) | Q(company__icontains=q) | Q(description__icontains=q)
        )
    if cleaned.get("location"):
        jobs = jobs.filter(location__icontains=cleaned["location"])
    if cleaned.get("arrangement"):
        jobs = jobs.filter(work_arrangement__in=cleaned["arrangement"])
    if cleaned.get("job_type"):
        jobs = jobs.filter(job_type__in=cleaned["job_type"])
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
    jobs = jobs.order_by(*SORT_ORDERS[sort])

    # How many filters are active, shown on the Filters button.
    filter_count = sum(
        1 for key in ("job_type", "arrangement", "posted", "closing") if cleaned.get(key)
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

    return render(
        request,
        "jobfinder/search_jobs.html",
        {
            "form": form,
            "jobs": jobs,
            "title_options": title_options,
            "location_options": location_options,
            "filter_count": filter_count,
        },
    )


def job_detail(request, pk):
    """/jobs/<pk>/ - one posting, with a Save button."""
    job = get_object_or_404(JobPosting, pk=pk)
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
def user_information(request):
    """/profile/ - the logged-in user's basic information."""
    return render(request, "jobfinder/user_information.html")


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

