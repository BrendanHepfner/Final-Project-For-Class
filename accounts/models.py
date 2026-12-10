from datetime import date

from django.contrib.auth.models import AbstractUser
from django.db import models


class LocationWeight(models.TextChoices):
    """How much CustomUser.default_location moves nearby jobs up the search results
    (jobfinder/location.py)."""

    HIGH = "high", "Top priority: nearby jobs first"
    MEDIUM = "medium", "A lot: nearby jobs rank much higher"
    LOW = "low", "A little: nearby jobs rank a bit higher"
    OFF = "off", "Don't use my location"


class CustomUser(AbstractUser):
    """Django's built-in User plus profile fields.

    Login fields (username, password, email, first/last name) come from
    AbstractUser. Everything added here is optional (blank/null) so an account
    can be created with just a username and password, then filled in later by
    the user information page or by parsing an uploaded resume.
    """

    # --- Personal info ---
    date_of_birth = models.DateField(null=True, blank=True)
    phone_number = models.CharField(max_length=20, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)

    # --- Job search ---
    # Where the user wants to work. Search puts jobs there first (see jobfinder/location.py)
    # unless they type a location in the search box. Changeable on the profile and search pages.
    default_location = models.CharField(
        "Default job location",
        max_length=100,
        blank=True,
        help_text="A city and state, like Missoula, MT. Jobs there show up first in search.",
    )
    location_weight = models.CharField(
        "How much location counts",
        max_length=10,
        choices=LocationWeight.choices,
        default=LocationWeight.HIGH,
    )

    # --- Links ---
    linkedin_url = models.URLField(blank=True)
    github_url = models.URLField(blank=True)
    portfolio_url = models.URLField(blank=True)

    # --- Education ---
    school = models.CharField(max_length=200, blank=True)
    degree = models.CharField(max_length=100, blank=True)
    major = models.CharField(max_length=100, blank=True)
    graduation_year = models.PositiveSmallIntegerField(null=True, blank=True)

    # --- Work ---
    current_job_title = models.CharField(max_length=150, blank=True)
    years_of_experience = models.PositiveSmallIntegerField(null=True, blank=True)
    summary = models.TextField(blank=True)
    # List of skill strings parsed from the resume, e.g. ["Python", "Django"]
    skills = models.JSONField(default=list, blank=True)

    # --- Resume ---
    resume = models.FileField(upload_to="resumes/%Y/%m/", null=True, blank=True)
    resume_text = models.TextField(blank=True)  # raw text extracted by pdfplumber
    resume_uploaded_at = models.DateTimeField(null=True, blank=True)

    @property
    def age(self):
        """Age in years, computed from date_of_birth (None if not set)."""
        if not self.date_of_birth:
            return None
        today = date.today()
        had_birthday = (today.month, today.day) >= (
            self.date_of_birth.month,
            self.date_of_birth.day,
        )
        return today.year - self.date_of_birth.year - (0 if had_birthday else 1)

    def __str__(self):
        return self.username
