from datetime import date

from django import forms
from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import CustomUser, LocationWeight

LOCATION_WIDGETS = {
    "default_location": forms.TextInput(
        attrs={"placeholder": "e.g. Missoula, MT", "autocomplete": "address-level2"}
    ),
}


class LocationFieldsMixin:
    """default_location and location_weight, both optional: leaving the weight out keeps
    the default (top priority)."""

    def setup_location_fields(self):
        self.fields["location_weight"].required = False
        self.fields["location_weight"].help_text = (
            "Typing a location in the search box searches only there, whatever this is set to."
        )

    def clean_default_location(self):
        return " ".join(self.cleaned_data["default_location"].split())  # tidy spaces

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
            "default_location",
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
        self.setup_location_fields()

    def clean_date_of_birth(self):
        dob = self.cleaned_data["date_of_birth"]
        if dob >= date.today():
            raise forms.ValidationError("Date of birth must be in the past.")
        return dob


class SearchLocationForm(LocationFieldsMixin, forms.ModelForm):
    """Change the default job location and its weight (profile page and search page)."""

    class Meta:
        model = CustomUser
        fields = ("default_location", "location_weight")
        widgets = LOCATION_WIDGETS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setup_location_fields()


class CustomUserChangeForm(UserChangeForm):
    class Meta:
        model = CustomUser
        fields = "__all__"
