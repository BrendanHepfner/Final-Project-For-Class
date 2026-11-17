from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import ApplicationForm, JobSearchForm
from .models import Application, JobPosting


def home(request):
    """/ - the homepage."""
    return render(request, "jobfinder/home.html")


def search_jobs(request):
    """/search/ - list active postings, filtered by keyword, location and job type."""
    form = JobSearchForm(request.GET or None)
    jobs = JobPosting.objects.filter(is_active=True)

    if form.is_valid():
        q = form.cleaned_data["q"]
        location = form.cleaned_data["location"]
        job_type = form.cleaned_data["job_type"]
        if q:
            jobs = jobs.filter(
                Q(title__icontains=q) | Q(company__icontains=q) | Q(description__icontains=q)
            )
        if location:
            jobs = jobs.filter(location__icontains=location)
        if job_type:
            jobs = jobs.filter(job_type=job_type)

    return render(request, "jobfinder/search_jobs.html", {"form": form, "jobs": jobs})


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
    """POST /jobs/<pk>/save/ - add a posting to My Tracker."""
    job = get_object_or_404(JobPosting, pk=pk)
    _, created = Application.objects.get_or_create(user=request.user, job=job)
    if created:
        messages.success(request, f"Saved {job.title} to My Tracker.")
    else:
        messages.info(request, "That job is already in My Tracker.")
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
    """/tracker/<pk>/delete/ - confirm, then remove from My Tracker."""
    application = get_object_or_404(Application, pk=pk, user=request.user)
    if request.method == "POST":
        application.delete()
        messages.success(request, "Removed from My Tracker.")
        return redirect("jobfinder:tracker")
    return render(
        request, "jobfinder/application_confirm_delete.html", {"application": application}
    )

