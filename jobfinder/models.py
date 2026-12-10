import uuid

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import format as date_format
from django.utils.html import format_html


def company_key(name):
    """Normalized company name used to match postings to a Company row.

    "Stripe, Inc." -> "stripe", "The Boeing Company" -> "boeing"
    """
    import re

    key = re.sub(r"[^a-z0-9& ]+", " ", (name or "").lower())
    key = re.sub(r"\b(the|inc|llc|ltd|corp|corporation|co|company|plc|gmbh)\b", " ", key)
    return " ".join(key.split())[:200]


class Company(models.Model):
    """An employer. Every JobPosting links to one through `employer`.

    Rows are created automatically from posting company names. Glassdoor fields
    (rating, size, headquarters...) are filled in when Glassdoor is configured;
    see jobfinder/scraper/glassdoor.py and JOB_DATA.md.
    """

    # Normalized name; see company_key(). Unique, so one row per employer.
    key = models.CharField(max_length=200, unique=True)
    name = models.CharField(max_length=200)
    website = models.URLField(max_length=500, blank=True)
    logo_url = models.URLField(max_length=500, blank=True)
    description = models.TextField(blank=True)
    industry = models.CharField(max_length=100, blank=True)
    sector = models.CharField(max_length=100, blank=True)
    size = models.CharField(max_length=100, blank=True)          # e.g. "10000+ Employees"
    revenue = models.CharField(max_length=100, blank=True)
    company_type = models.CharField(max_length=100, blank=True)  # e.g. "Company - Public"
    headquarters = models.CharField(max_length=200, blank=True)
    founded_year = models.PositiveSmallIntegerField(null=True, blank=True)
    ceo_name = models.CharField(max_length=200, blank=True)

    # ---- Glassdoor. Ratings are out of 5; *_rate fields are 0-100 percentages.
    # glassdoor_id can be corrected in admin if the name matched the wrong company.
    glassdoor_id = models.CharField(max_length=50, blank=True)
    glassdoor_url = models.URLField(max_length=500, blank=True)
    rating = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    rating_career_opportunities = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    rating_compensation_benefits = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    rating_culture_values = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    rating_diversity_inclusion = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    rating_senior_management = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    rating_work_life_balance = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    ceo_approval_rate = models.PositiveSmallIntegerField(null=True, blank=True)
    recommend_to_friend_rate = models.PositiveSmallIntegerField(null=True, blank=True)
    reviews_count = models.PositiveIntegerField(null=True, blank=True)
    # Last time Glassdoor was asked about this company (set even if nothing was found,
    # so it isn't asked again until RATING_CACHE_DAYS pass).
    glassdoor_checked_at = models.DateTimeField(null=True, blank=True)
    glassdoor_error = models.CharField(max_length=300, blank=True)
    # Glassdoor's full company response, for anything not copied into a column.
    glassdoor_data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "companies"

    def __str__(self):
        return self.name

    @property
    def sub_ratings(self):
        """[(label, value)] for the Glassdoor category ratings that are set."""
        pairs = [
            ("Career opportunities", self.rating_career_opportunities),
            ("Compensation & benefits", self.rating_compensation_benefits),
            ("Culture & values", self.rating_culture_values),
            ("Diversity & inclusion", self.rating_diversity_inclusion),
            ("Senior management", self.rating_senior_management),
            ("Work/life balance", self.rating_work_life_balance),
        ]
        return [(label, value) for label, value in pairs if value is not None]


class CompanyBoard(models.Model):
    """A company's public job board that the fetcher downloads (see jobfinder/scraper/).

    Rows are created from jobfinder/scraper/companies.json the first time refresh_jobs
    runs, or when a user adds a careers site on their information page. The team can
    add, edit or switch off boards in admin.
    """

    class ATS(models.TextChoices):
        GREENHOUSE = "greenhouse", "Greenhouse"
        LEVER = "lever", "Lever"
        ASHBY = "ashby", "Ashby"
        WORKDAY = "workday", "Workday"
        SMARTRECRUITERS = "smartrecruiters", "SmartRecruiters"

    name = models.CharField(max_length=200)
    # Which applicant-tracking system hosts the board, and the company's id on it,
    # e.g. ats="greenhouse", slug="discord" -> boards-api.greenhouse.io/v1/boards/discord/jobs
    # Workday slugs are "<tenant>/<site>" and also need `host`.
    ats = models.CharField("ATS", max_length=20, choices=ATS.choices)
    slug = models.CharField(max_length=100)
    # Workday only, e.g. "nvidia.wd5.myworkdayjobs.com".
    host = models.CharField(max_length=200, blank=True)
    # The careers page a user typed in, if this board was added from the site.
    careers_url = models.URLField(max_length=500, blank=True)
    industry = models.CharField(max_length=100, blank=True)
    # Unchecked boards are skipped by the fetcher.
    is_active = models.BooleanField(default=True)
    # Filled in by the fetcher after each attempt.
    last_fetched = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)
    job_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["ats", "slug"], name="unique_board")
        ]

    def __str__(self):
        return f"{self.name} ({self.get_ats_display()})"

    @property
    def key(self):
        """Prefix of external_id for this board's postings, e.g. "greenhouse:discord"."""
        return f"{self.ats}:{self.slug}"


class JobFetchLog(models.Model):
    """One row per call the fetcher makes to a job source.

    Used to avoid repeating the same keyword search too often, and to see what
    happened (in admin) when a source returns nothing.
    """

    source = models.CharField(max_length=20)
    # Keyword and location sent to the source. Blank for full-board downloads.
    query = models.CharField(max_length=200, blank=True)
    location = models.CharField(max_length=200, blank=True)
    fetched_at = models.DateTimeField(default=timezone.now)
    job_count = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-fetched_at"]
        indexes = [models.Index(fields=["source", "query", "location", "fetched_at"])]

    def __str__(self):
        return f"{self.source} '{self.query}' @ {self.fetched_at:%Y-%m-%d %H:%M}"


class JobPosting(models.Model):
    """A job or internship. Added by the refresh_jobs command or by the team in admin."""

    class Source(models.TextChoices):
        MANUAL = "manual", "Added by hand"
        GREENHOUSE = "greenhouse", "Greenhouse"
        LEVER = "lever", "Lever"
        ASHBY = "ashby", "Ashby"
        REMOTIVE = "remotive", "Remotive"
        ADZUNA = "adzuna", "Adzuna"
        USAJOBS = "usajobs", "USAJOBS"
        JSEARCH = "jsearch", "JSearch"
        GLASSDOOR = "glassdoor", "Glassdoor"
        WORKDAY = "workday", "Workday"
        SMARTRECRUITERS = "smartrecruiters", "SmartRecruiters"
        GITHUB = "github", "GitHub job lists"

    class ExperienceLevel(models.TextChoices):
        INTERN = "intern", "Internship"
        ENTRY = "entry", "Entry level"
        MID = "mid", "Mid level"
        SENIOR = "senior", "Senior"

    class Degree(models.TextChoices):
        ASSOCIATE = "associate", "Associate's"
        BACHELOR = "bachelor", "Bachelor's"
        MASTER = "master", "Master's"
        PHD = "phd", "PhD"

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

    # ---- Filled in by the fetcher (jobfinder/scraper/). Blank on hand-added postings
    # unless the team fills them in admin.
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.MANUAL)
    # The company board this posting came from (company boards only, not aggregators).
    board = models.ForeignKey(
        CompanyBoard, on_delete=models.SET_NULL, null=True, blank=True, related_name="postings"
    )
    # The employer, with its Glassdoor rating and details. Set for every posting
    # (matched on company name); `company` above stays the name as the source wrote it.
    employer = models.ForeignKey(
        Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="postings"
    )
    # The source's original record for this posting (long description HTML removed),
    # so fields we don't have columns for are never lost.
    raw_data = models.JSONField(default=dict, blank=True)
    # Set when this posting repeats another one (same title, company, location and pay;
    # see jobfinder/scraper/dedupe.py). Search shows only postings where this is null.
    duplicate_of = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="duplicates"
    )
    industry = models.CharField(max_length=100, blank=True)
    # Yearly pay in US dollars (hourly pay is multiplied by 2080). Blank when not listed.
    salary_min = models.PositiveIntegerField(null=True, blank=True)
    salary_max = models.PositiveIntegerField(null=True, blank=True)
    # Pay as the posting words it, e.g. "$120,000 - $150,000".
    salary_text = models.CharField(max_length=200, blank=True)
    # Guessed from the title and the years of experience asked for.
    experience_level = models.CharField(
        max_length=10, choices=ExperienceLevel.choices, blank=True
    )
    min_years_experience = models.PositiveSmallIntegerField(null=True, blank=True)
    # Lowest degree the description mentions, and whether it reads as required.
    degree = models.CharField(max_length=10, choices=Degree.choices, blank=True)
    degree_required = models.BooleanField(default=False)
    # The sentence fragment that mentions a security clearance. Blank if none.
    clearance = models.CharField(max_length=200, blank=True)
    # For resume matching (jobfinder/matching/). Skills from the shared vocabulary found in
    # the title + description, e.g. ["python", "sql"]; compare with Resume.skills.
    # None = not computed yet (every refresh fills these in).
    skills = models.JSONField(null=True, blank=True, default=None)
    # Stem counts of the title + description, packed (matching.text.encode_terms). Internal.
    match_terms = models.BinaryField(null=True, blank=True, editable=False)
    # When the fetcher first and most recently saw the posting on its source.
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-date_posted", "title"]
        indexes = [
            models.Index(fields=["source", "is_active"]),
            # Everything search needs to filter and sort open postings, in its default order,
            # so listing them never reads the (wide) table itself.
            models.Index(
                name="search_listing",
                fields=["is_active", "duplicate_of", "-date_posted", "title", "expires_at", "job_type", "work_arrangement",
                        "experience_level", "location", "company", "salary_max", "salary_min", "employer"],
            ),
            # Postings still waiting for match features. Every search asks whether there are any
            # (scraper.refresh_in_background_if_stale); without this it reads every row, since
            # `skills` is stored after the long description.
            models.Index(name="needs_match_features", fields=["is_active"], condition=models.Q(skills__isnull=True)),
        ]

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

    @property
    def salary_display(self):
        """Pay as one short string, or "" when the posting doesn't list it."""
        if self.salary_text:
            return self.salary_text
        if self.salary_min and self.salary_max and self.salary_min != self.salary_max:
            return f"${self.salary_min:,} - ${self.salary_max:,}"
        if self.salary_min or self.salary_max:
            return f"${(self.salary_min or self.salary_max):,}"
        return ""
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


def random_token():
    return uuid.uuid4().hex


class MatchIndexState(models.Model):
    """One row (pk 1) telling whether the saved match index is current (matching/index.py)."""

    database = models.CharField(max_length=32, default=random_token)  # never changes
    token = models.CharField(max_length=32, default=random_token)  # new whenever postings change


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


class UserCompanySite(models.Model):
    """A careers site a user asked us to pull jobs from (added on /profile/).

    The CompanyBoard it points to is shared, so its postings show up in everyone's
    search. Removing the last UserCompanySite for a user-added board switches it off.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="company_sites"
    )
    board = models.ForeignKey(CompanyBoard, on_delete=models.CASCADE, related_name="user_sites")
    url = models.URLField("Careers page", max_length=500)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["board__name"]
        constraints = [
            models.UniqueConstraint(fields=["user", "board"], name="unique_user_board")
        ]

    def __str__(self):
        return f"{self.user}: {self.board}"
