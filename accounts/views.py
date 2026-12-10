from django.contrib import messages
from django.contrib.auth import logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.messages.views import SuccessMessageMixin
from django.shortcuts import redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.http import require_POST
from django.views.generic import CreateView

from jobfinder import scraper
from jobfinder.forms import DEFAULT_RADIUS, RADIUS_CHOICES, CompanySiteForm, HomeLocationForm

from .forms import CustomUserCreationForm, DefaultFiltersForm, DeleteAccountForm, ProfileForm
from .models import CustomUser, LocationWeight
from .validators import PASSWORD_RULES


class SignUpView(SuccessMessageMixin, CreateView):
    form_class = CustomUserCreationForm
    success_url = reverse_lazy("login")
    template_name = "registration/signup.html"
    success_message = "Account created. Log in to get started."
    extra_context = {"password_rules": PASSWORD_RULES}


# ---------------------------------------------------------------- Settings page

WEIGHT_LABELS = [
    (LocationWeight.HIGH, "First"),
    (LocationWeight.MEDIUM, "Much higher"),
    (LocationWeight.LOW, "A bit higher"),
    (LocationWeight.OFF, "No preference"),
]

def _open_settings(section):
    """Back to Settings with that section still open."""
    return redirect(f"{reverse('settings')}?open={section}")


@login_required
def settings_page(request, open_section="", **forms):
    """/accounts/settings/ - everything the user can change, one row per setting.

    `forms` lets a view that rejected what was typed show its form again with the errors.
    """
    user = request.user
    filters_form = DefaultFiltersForm(initial={
        "job_types": user.default_job_types, "arrangements": user.default_arrangements,
    })
    password_form = forms.get("password_form") or PasswordChangeForm(user)
    location_form = forms.get("location_form") or HomeLocationForm(initial={
        "home_location": user.home_location, "search_radius": user.search_radius or DEFAULT_RADIUS,
        "location_weight": user.location_weight,
    })
    company_sites = user.company_sites.select_related("board")
    filter_count = len(user.default_job_types) + len(user.default_arrangements)
    radius = location_form["search_radius"].value() or DEFAULT_RADIUS
    weight = location_form["location_weight"].value() or user.location_weight
    return render(request, "accounts/settings.html", {
        "open": open_section or request.GET.get("open", "appearance"),
        "themes": CustomUser.Theme.choices,
        "text_sizes": CustomUser.TextSize.choices,
        "location_form": location_form,
        # (value, short label, is it the chosen one) for the distance buttons
        "distances": [(value, "Any" if value == "any" else f"{value} mi", value == radius)
                      for value, _ in RADIUS_CHOICES],
        # The same for how nearby jobs rank when the distance is "Any"
        "weights": [(value, label, value == weight) for value, label in WEIGHT_LABELS],
        "filters_form": filters_form,
        "filters_summary": f"{filter_count} on" if filter_count else "None",
        "site_form": forms.get("site_form") or CompanySiteForm(),
        "company_sites": company_sites,
        "sites_summary": f"{len(company_sites)} added" if company_sites else "None",
        "password_form": password_form,
        "password_rules": PASSWORD_RULES,
        "delete_form": forms.get("delete_form") or DeleteAccountForm(user),
    })


@login_required
@require_POST
def save_appearance(request):
    """The theme and text size buttons: each saves as soon as it's clicked."""
    section = "appearance"
    if request.POST.get("theme") in CustomUser.Theme.values:
        request.user.theme = request.POST["theme"]
        request.user.save(update_fields=["theme"])
    if request.POST.get("text_size") in CustomUser.TextSize.values:
        request.user.text_size = request.POST["text_size"]
        request.user.save(update_fields=["text_size"])
        section = "text"
    return _open_settings(section)


@login_required
@require_POST
def save_default_filters(request):
    form = DefaultFiltersForm(request.POST)
    if form.is_valid():
        request.user.default_job_types = form.cleaned_data["job_types"]
        request.user.default_arrangements = form.cleaned_data["arrangements"]
        request.user.save(update_fields=["default_job_types", "default_arrangements"])
        messages.success(request, "Default filters saved.")
    return _open_settings("filters")


@login_required
@require_POST
def change_password(request):
    form = PasswordChangeForm(request.user, request.POST)
    if not form.is_valid():
        return settings_page(request, open_section="password", password_form=form)
    form.save()
    update_session_auth_hash(request, form.user)  # stay logged in
    messages.success(request, "Password changed.")
    return _open_settings("password")


@login_required
@require_POST
def delete_account(request):
    """Removes the account and everything that belongs to it, after checking the password."""
    form = DeleteAccountForm(request.user, request.POST)
    if not form.is_valid():
        return settings_page(request, open_section="delete", delete_form=form)
    user = request.user
    for site in list(user.company_sites.select_related("board")):
        scraper.remove_company_site(site)
    # Deleting the account removes the database rows; the uploaded files need removing too.
    for resume in user.resumes.all():
        resume.file.delete(save=False)
    if user.resume:
        user.resume.delete(save=False)
    logout(request)
    user.delete()
    messages.success(request, "Your account has been deleted.")
    return redirect("jobfinder:home")


@login_required
@require_POST
def edit_profile(request):
    """The name and email form on My Information."""
    from jobfinder.views import user_information

    form = ProfileForm(request.POST, instance=CustomUser.objects.get(pk=request.user.pk))
    if not form.is_valid():
        return user_information(request, profile_form=form)
    form.save()
    messages.success(request, "Your information was updated.")
    return redirect("jobfinder:user_information")

