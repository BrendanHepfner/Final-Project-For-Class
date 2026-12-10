from django import forms
from django.utils.html import format_html, format_html_join

from . import geo
from .models import Application, JobPosting

# How far from a typed city to look, in miles. "any" = no limit.
RADIUS_CHOICES = [
    ("10", "Within 10 miles"),
    ("25", "Within 25 miles"),
    ("50", "Within 50 miles"),
    ("100", "Within 100 miles"),
    ("any", "Any distance"),
]
DEFAULT_RADIUS = "50"


class JobSearchForm(forms.Form):
    q = forms.CharField(
        required=False,
        label="Job Title",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Start typing a job title",
                "autocomplete": "off",
            }
        ),
    )
    location = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Start typing a location",
                "autocomplete": "off",
            }
        ),
    )
    radius = forms.ChoiceField(
        required=False,
        label="Distance",
        initial=DEFAULT_RADIUS,
        choices=RADIUS_CHOICES,
        widget=forms.Select(attrs={"class": "within", "aria-label": "Distance"}),
    )
    job_type = forms.MultipleChoiceField(
        required=False,
        choices=JobPosting.JobType.choices,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )
    level = forms.MultipleChoiceField(
        required=False,
        label="Experience level",
        choices=JobPosting.ExperienceLevel.choices,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )
    posted = forms.ChoiceField(
        required=False,
        label="Posted",
        choices=[
            ("", "Any time"),
            ("7", "Past 7 days"),
            ("30", "Past 30 days"),
            ("90", "Past 90 days"),
        ],
    )
    closing = forms.ChoiceField(
        required=False,
        label="Deadline",
        choices=[
            ("", "Any deadline"),
            ("7", "Next 7 days"),
            ("30", "Next 30 days"),
            ("none", "No deadline"),
        ],
    )
    arrangement = forms.MultipleChoiceField(
        required=False,
        label="On-site / Remote",
        choices=JobPosting.WorkArrangement.choices,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
    )
    sort = forms.ChoiceField(
        required=False,
        label="Sort by",
        initial="newest",
        choices=[
            ("newest", "Newest"),
            ("closest", "Closest first"),
            ("salary", "Highest salary"),
            ("expiring", "Expiring soon"),
            ("title", "A-Z"),
            ("company", "Company A-Z"),
            ("rating", "Company rating"),
            ("oldest", "Oldest"),
        ],
    )
    # Shown once the user has uploaded a resume (see __init__).
    resume = forms.ChoiceField(required=False, label="Match against")

    MATCH_SORT = ("match", "Best match")
    # "Match against: None" - show the plain results (no scores), as if no resume were uploaded.
    NO_RESUME = "none"

    def __init__(self, *args, resumes=(), title_options=(), location_options=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.title_options = title_options
        self.location_options = location_options
        self.has_resume = bool(resumes)
        # The first resume (the primary) is the default; "None" goes last.
        self.fields["resume"].choices = [(str(r.pk), r.name) for r in resumes] + [(self.NO_RESUME, "None")]
        if resumes:
            self.fields["sort"].choices = [self.MATCH_SORT, *self.fields["sort"].choices]
            self.fields["sort"].initial = "match"

    @property
    def filter_count(self):
        """How many filters are active: the Filters button badge, and whether the panel starts open.

        Matching against "None" counts, and so does a sort other than the default. The
        default is "Best match" when a resume is being matched against, else "Newest".
        """
        cleaned = self.cleaned_data if self.is_bound and self.is_valid() else {}
        count = sum(
            1 for key in ("job_type", "level", "arrangement", "posted", "closing") if cleaned.get(key)
        )
        matching = self.has_resume and cleaned.get("resume") != self.NO_RESUME
        if self.has_resume and not matching:
            count += 1
        sort = cleaned.get("sort")
        if sort == self.MATCH_SORT[0] and not matching:
            sort = "newest"  # the view does the same: no resume, nothing to match against
        if sort not in (None, "", self.MATCH_SORT[0] if matching else "newest"):
            count += 1
        return count

    def filter_button(self):
        """The 'Filters' toggle button, with a badge for the active filter count."""
        badge = (
            format_html(' <span class="badge rounded-pill text-bg-primary ms-1">{}</span>', self.filter_count)
            if self.filter_count
            else ""
        )
        return format_html(
            '<button class="btn btn-outline-primary btn-sm" type="button" '
            'data-bs-toggle="collapse" data-bs-target="#filterPanel" aria-controls="filterPanel">'
            '<i class="bi bi-funnel me-1"></i>Filters{}</button>',
            badge,
        )

    def datalists(self):
        """Autofill suggestion lists for the title and location boxes."""
        def options(values):
            return format_html_join("", '<option value="{}"></option>', ((v,) for v in values))

        return format_html(
            '<datalist id="job-title-options">{}</datalist>'
            '<datalist id="location-options">{}</datalist>',
            options(self.title_options),
            options(self.location_options),
        )


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = Application
        fields = ["status", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 5})}


class HomeLocationForm(forms.Form):
    """My Information: where search starts when no location is typed."""

    home_location = forms.CharField(
        required=False,
        label="City and state",
        max_length=100,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Missoula, MT"}),
    )
    search_radius = forms.ChoiceField(
        required=False,
        label="Usual distance",
        choices=RADIUS_CHOICES,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def clean_home_location(self):
        value = self.cleaned_data["home_location"].strip()
        if value and not geo.find(value):
            raise forms.ValidationError("We couldn't find that place. Try a city and state, like Missoula, MT.")
        return value


class CompanySiteForm(forms.Form):
    url = forms.CharField(
        label="Company careers page",
        max_length=500,
        widget=forms.TextInput(attrs={"placeholder": "e.g. careers.roblox.com"}),
    )

    def clean_url(self):
        from django.core.validators import URLValidator

        from .scraper.sites import normalize_url

        url = normalize_url(self.cleaned_data["url"])
        URLValidator(schemes=["http", "https"])(url)
        return url
