from datetime import date

from django import forms
from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from jobfinder import geo
from jobfinder.models import JobPosting

from .models import CustomUser, LocationWeight

LOCATION_WIDGETS = {
    "home_location": forms.TextInput(
        attrs={"placeholder": "e.g. Missoula, MT", "autocomplete": "address-level2"}
    ),
}


class LocationFieldsMixin:
    """home_location and location_weight at signup, both optional: leaving the weight out
    keeps the default (top priority)."""

    def setup_location_fields(self):
        self.fields["home_location"].label = "Home location"
        self.fields["location_weight"].required = False

    def clean_home_location(self):
        value = " ".join(self.cleaned_data["home_location"].split())  # tidy spaces
        if value and not geo.find(value):
            raise forms.ValidationError("We couldn't find that place. Try a city and state, like Missoula, MT.")
        return value

    def clean_location_weight(self):
        return self.cleaned_data["location_weight"] or LocationWeight.HIGH


class CustomUserCreationForm(LocationFieldsMixin, UserCreationForm):
    class Meta:
        model = CustomUser
        fields = UserCreationForm.Meta.fields + (
            "first_name",
            "last_name",
            "email",
            "date_of_birth",
            "home_location",
            "location_weight",
        )
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}),
            **LOCATION_WIDGETS,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # These are optional on the model, but required at signup.
        for name in ("first_name", "last_name", "email", "date_of_birth"):
            self.fields[name].required = True
        self.fields["password1"].help_text = ""  # the page shows the rules as a checklist
        self.setup_location_fields()

    def save(self, commit=True):
        # A location given at signup starts with "Any" distance: every job, nearby ones first.
        if self.instance.home_location:
            self.instance.search_radius = "any"
        return super().save(commit)

    def clean_date_of_birth(self):
        dob = self.cleaned_data["date_of_birth"]
        if dob >= date.today():
            raise forms.ValidationError("Date of birth must be in the past.")
        return dob


class CustomUserChangeForm(UserChangeForm):
    class Meta:
        model = CustomUser
        fields = "__all__"


class ProfileForm(forms.ModelForm):
    """My Information: change your name and email."""

    class Meta:
        model = CustomUser
        fields = ["first_name", "last_name", "email"]
        widgets = {name: forms.TextInput(attrs={"class": "form-control"}) for name in ("first_name", "last_name")}
        widgets["email"] = forms.EmailInput(attrs={"class": "form-control"})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = True


class DefaultFiltersForm(forms.Form):
    """Settings: filters that are ticked on every new search."""

    # CheckboxSelectMultiple gives every box its own id, which each button's <label> needs.
    job_types = forms.MultipleChoiceField(
        required=False, label="Job type", choices=JobPosting.JobType.choices,
        widget=forms.CheckboxSelectMultiple)
    arrangements = forms.MultipleChoiceField(
        required=False, label="Work style", choices=JobPosting.WorkArrangement.choices,
        widget=forms.CheckboxSelectMultiple)


class DeleteAccountForm(forms.Form):
    """Settings: deleting the account asks for the password first."""

    password = forms.CharField(widget=forms.PasswordInput)

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError("That password isn't right.")
        return password

