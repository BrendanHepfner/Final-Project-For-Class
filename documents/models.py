import uuid
from pathlib import Path

from django.conf import settings
from django.db import models
from django.urls import reverse

from jobfinder.models import JobPosting


def resume_upload_path(instance, filename):
    # Random file name, so one user's resume URL can't be guessed from another's.
    return f"resumes/{instance.user_id}/{uuid.uuid4().hex}{Path(filename).suffix.lower()}"


class Resume(models.Model):
    """One uploaded resume, parsed into a profile (documents/parsing.py).

    Stored like the job data so the two compare directly:

        Resume.skills     <->  JobPosting.skills                (same skill vocabulary)
        Resume.total_yoe  <->  JobPosting.min_years_experience
        Resume.degree     <->  JobPosting.degree                (same Degree choices)
        Resume.match_terms<->  JobPosting.match_terms           (term index for TF-IDF)

    A user can keep several (e.g. one for software, one for hardware); search scores
    results against the primary one unless another is picked.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="resumes")
    name = models.CharField(max_length=200)
    file = models.FileField(upload_to=resume_upload_path, max_length=300)
    filename = models.CharField(max_length=255)  # the name it was uploaded with
    is_primary = models.BooleanField(default=False)
    raw_text = models.TextField(blank=True)
    # The parsed resume: name, email, phone, location, linkedin, github, website, summary,
    # skills, education[], experience[], projects[], certifications[], total_yoe.
    # Shape: documents.parsing.EMPTY_PROFILE.
    profile = models.JSONField(default=dict, blank=True)
    parser_version = models.CharField(max_length=10, blank=True)
    edited = models.BooleanField(default=False)  # the user corrected the parsed profile

    # Comparable columns (see the class docstring). Rebuilt whenever the profile changes.
    skills = models.JSONField(default=list, blank=True)  # lowercase, e.g. ["python", "sql"]
    total_yoe = models.FloatField(default=0)
    degree = models.CharField(max_length=10, choices=JobPosting.Degree.choices, blank=True)
    match_terms = models.BinaryField(editable=False, default=b"")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_primary", "-created_at"]

    def __str__(self):
        return f"{self.name} ({self.user})"

    def get_absolute_url(self):
        return reverse("documents:resume_detail", args=[self.pk])

    def rebuild_match_fields(self):
        from .parsing import match_fields

        for field, value in match_fields(self.profile or {}, self.raw_text).items():
            setattr(self, field, value)
