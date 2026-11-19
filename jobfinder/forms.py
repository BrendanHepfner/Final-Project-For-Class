from django import forms

from .models import Application, JobPosting, JobSearchSettings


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


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = Application
        fields = ["status", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 5})}


class ApiKeysForm(forms.ModelForm):
    """The user's own API keys (profile page). Secret fields are never shown back:
    leaving one blank keeps the saved value; tick "Remove all saved keys" to clear."""

    SECRET_FIELDS = ("adzuna_app_key", "usajobs_api_key", "rapidapi_key")

    clear_keys = forms.BooleanField(
        required=False, label="Remove all saved keys",
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    class Meta:
        model = JobSearchSettings
        fields = ["adzuna_app_id", "adzuna_app_key", "usajobs_api_key", "usajobs_email", "rapidapi_key"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.SECRET_FIELDS:
            saved = getattr(self.instance, name, "")
            self.fields[name].widget = forms.PasswordInput(
                render_value=False,
                attrs={"autocomplete": "off",
                       "placeholder": f"Saved (ends in {saved[-4:]}). Leave blank to keep" if saved
                       else "Not set"},
            )

    def clean(self):
        cleaned = super().clean()
        for name in self.SECRET_FIELDS:
            if not cleaned.get(name):
                cleaned[name] = getattr(self.instance, name, "")  # keep the saved key
        if cleaned.get("clear_keys"):
            for name in self._meta.fields:
                cleaned[name] = ""
        return cleaned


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
