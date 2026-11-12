from django import forms

from .models import Application, JobPosting


class JobSearchForm(forms.Form):
    q = forms.CharField(
        required=False,
        label="Keywords",
        widget=forms.TextInput(attrs={"placeholder": "e.g. marketing, software engineer"}),
    )
    location = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "e.g. Missoula, Remote"}),
    )
    job_type = forms.ChoiceField(
        required=False,
        choices=[("", "Any type")] + list(JobPosting.JobType.choices),
    )


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = Application
        fields = ["status", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 5})}

