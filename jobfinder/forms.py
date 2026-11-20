from django import forms
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from .models import Application, JobPosting


class JobSearchForm(forms.Form):
    q = forms.CharField(
        required=False,
        label="Job Title",
        widget=forms.TextInput(
            attrs={
                "placeholder": "Start typing a job title",
                "list": "job-title-options",
                "autocomplete": "off",
            }
        ),
    )
    location = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Start typing a location",
                "list": "location-options",
                "autocomplete": "off",
            }
        ),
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

    def __init__(self, *args, resumes=(), title_options=(), location_options=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.title_options = title_options
        self.location_options = location_options
        self.has_resume = bool(resumes)
        self.fields["resume"].choices = [(str(r.pk), r.name) for r in resumes]
        if resumes:
            self.fields["sort"].choices = [self.MATCH_SORT, *self.fields["sort"].choices]
            self.fields["sort"].initial = "match"

    @property
    def filter_count(self):
        """How many filters are active, shown on the Filters button."""
        cleaned = getattr(self, "cleaned_data", {}) if self.is_bound else {}
        count = sum(
            1
            for key in ("job_type", "level", "arrangement", "posted", "closing")
            if cleaned.get(key)
        )
        # Best match is the default order once a resume is uploaded, so it isn't a filter.
        default_sort = "match" if self.has_resume else "newest"
        if cleaned.get("sort") not in (None, "", default_sort):
            count += 1
        return count

    def _checkbox_group(self, name, heading):
        boxes = format_html_join(
            "",
            '<div class="form-check">{} <label class="form-check-label" for="{}">{}</label></div>',
            ((c.tag(), c.id_for_label, c.choice_label) for c in self[name]),
        )
        return format_html(
            '<div class="col-6 col-md-4 col-lg"><span class="form-label d-block">{}</span>{}</div>',
            heading,
            boxes,
        )

    def _select(self, name):
        field = self[name]
        return format_html(
            '<div class="col-6 col-md-4 col-lg">{} {}</div>', field.label_tag(), field
        )

    def filter_button(self):
        """The 'Filters' toggle button, with a badge for the active filter count."""
        badge = (
            format_html(' <span class="badge text-bg-primary">{}</span>', self.filter_count)
            if self.filter_count
            else ""
        )
        return format_html(
            '<button class="btn btn-outline-primary w-100" type="button" '
            'data-bs-toggle="collapse" data-bs-target="#filterPanel" aria-controls="filterPanel">'
            '<i class="bi bi-funnel"></i> Filters{}</button>',
            badge,
        )

    def filter_panel(self):
        """The collapsible panel holding every filter field."""
        return format_html(
            '<div class="collapse{} mt-3" id="filterPanel"><div class="card card-body">'
            '<div class="row g-3">{}{}{}{}{}</div>'
            '<div class="mt-3 d-flex gap-2">'
            '<button type="submit" class="btn btn-primary">Apply filters</button>'
            '<a class="btn btn-outline-secondary" href="{}">Clear all</a>'
            "</div></div></div>",
            " show" if self.filter_count else "",
            self._checkbox_group("job_type", "Job type"),
            self._checkbox_group("arrangement", "On-site / Remote"),
            self._select("posted"),
            self._select("closing"),
            self._select("sort"),
            reverse("jobfinder:search_jobs"),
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
