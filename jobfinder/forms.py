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
            ("oldest", "Oldest"),
        ],
    )


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = Application
        fields = ["status", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 5})}

