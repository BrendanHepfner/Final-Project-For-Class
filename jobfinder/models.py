from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as date_format
from django.utils.html import format_html


class JobPosting(models.Model):
    """A job or internship. Added by the refresh_jobs command or by the team in admin."""

    class JobType(models.TextChoices):
        FULL_TIME = "full_time", "Full-time"
        PART_TIME = "part_time", "Part-time"
        INTERNSHIP = "internship", "Internship"
        CONTRACT = "contract", "Contract"

    class WorkArrangement(models.TextChoices):
        ON_SITE = "on_site", "On-site"
        REMOTE = "remote", "Remote"
        HYBRID = "hybrid", "Hybrid"

    title = models.CharField(max_length=200)
    company = models.CharField(max_length=200)
    location = models.CharField(max_length=200, blank=True)
    job_type = models.CharField(
        max_length=20, choices=JobType.choices, default=JobType.FULL_TIME
    )
    work_arrangement = models.CharField(
        "On-site / Remote",
        max_length=10,
        choices=WorkArrangement.choices,
        default=WorkArrangement.ON_SITE,
    )
    description = models.TextField(blank=True)
    apply_url = models.URLField(max_length=500)
    date_posted = models.DateField(null=True, blank=True)
    # Last day to apply. Blank means no known deadline.
    expires_at = models.DateField(null=True, blank=True)
    # ID of the job on its board (e.g. "greenhouse:discord:12345").
    # Blank for postings the team adds by hand.
    external_id = models.CharField(max_length=200, unique=True, null=True, blank=True)
    # False hides the posting from search without deleting it,
    # so students keep it in Saved Jobs.
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-date_posted", "title"]

    def __str__(self):
        return f"{self.title} at {self.company}"

    def get_absolute_url(self):
        return reverse("jobfinder:job_detail", args=[self.pk])

    @property
    def is_expired(self):
        """True once the expiry date has passed. A posting stays open through its expiry date."""
        return self.expires_at is not None and self.expires_at < timezone.localdate()

    @property
    def days_left(self):
        """Days until the posting expires: None with no expiry date, negative once expired."""
        if self.expires_at is None:
            return None
        return (self.expires_at - timezone.localdate()).days

    def closing_badge(self):
        """Badge showing the closing date, highlighted when it is a week or less away."""
        if self.expires_at is None:
            return ""
        style = "text-bg-warning" if self.days_left <= 7 else "text-bg-light border"
        return format_html(
            '<span class="badge {} ms-1">Closes {}</span>',
            style,
            date_format(self.expires_at, "M j"),
        )


class Application(models.Model):
    """One row each time a student saves a job."""

    class Status(models.TextChoices):
        SAVED = "saved", "Saved"
        APPLIED = "applied", "Applied"
        INTERVIEW = "interview", "Interview"
        OFFER = "offer", "Offer"
        REJECTED = "rejected", "Rejected"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="applications"
    )
    job = models.ForeignKey(
        JobPosting, on_delete=models.CASCADE, related_name="applications"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SAVED)
    notes = models.TextField(blank=True)
    date_added = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date_added"]
        constraints = [
            models.UniqueConstraint(fields=["user", "job"], name="unique_user_job")
        ]

    def __str__(self):
        return f"{self.user} - {self.job} ({self.get_status_display()})"
