from django import forms
from django.conf import settings

from .parsing import ALLOWED_EXTENSIONS


class _PlainLabels(forms.Form):
    """Field names without a colon after them, like the rest of the site."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("label_suffix", "")
        super().__init__(*args, **kwargs)


class ResumeUploadForm(_PlainLabels):
    document = forms.FileField(
        label="Resume file",
        help_text=f"PDF, DOCX or TXT, up to {settings.RESUME_MAX_BYTES // (1024 * 1024)} MB.",
        widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": ",".join(ALLOWED_EXTENSIONS)}),
    )
    name = forms.CharField(
        required=False, max_length=200, label="Name (optional)",
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "e.g. Software resume"}),
    )


class ResumeEditForm(_PlainLabels):
    """Fix what the parser got wrong. These are the parts the pairing score uses."""

    name = forms.CharField(max_length=200, widget=forms.TextInput(attrs={"class": "form-control"}))
    skills = forms.CharField(
        required=False,
        help_text="Comma-separated. Skills the job postings ask for are matched against these.",
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    total_yoe = forms.DecimalField(
        label="Years of experience", min_value=0, max_value=60, decimal_places=1,
        help_text="Full-time equivalent. Count internships and co-ops for their actual length.",
        widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.1"}),
    )
    summary = forms.CharField(required=False, widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}))

    @classmethod
    def for_resume(cls, resume, data=None):
        p = resume.profile or {}
        return cls(data, initial={
            "name": resume.name, "skills": ", ".join(p.get("skills") or []),
            "total_yoe": p.get("total_yoe") or 0, "summary": p.get("summary") or "",
        })

    def updated_profile(self, profile):
        p = dict(profile or {})
        seen, skills = set(), []
        for s in self.cleaned_data["skills"].split(","):
            s = s.strip()
            if s and s.lower() not in seen:
                seen.add(s.lower())
                skills.append(s)
        p["skills"] = skills
        # Typing a skill back in undoes removing it.
        p["skills_removed"] = [s for s in p.get("skills_removed") or [] if s not in seen]
        p["total_yoe"] = float(self.cleaned_data["total_yoe"])
        p["summary"] = self.cleaned_data["summary"].strip()
        return p
