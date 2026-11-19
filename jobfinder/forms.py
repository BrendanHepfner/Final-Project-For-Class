from django import forms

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

    def __init__(self, *args, resumes=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.has_resume = bool(resumes)
        self.fields["resume"].choices = [(str(r.pk), r.name) for r in resumes]
        if resumes:
            self.fields["sort"].choices = [self.MATCH_SORT, *self.fields["sort"].choices]
            self.fields["sort"].initial = "match"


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
