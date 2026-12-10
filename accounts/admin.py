from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .forms import CustomUserChangeForm, CustomUserCreationForm
from .models import CustomUser


class CustomUserAdmin(UserAdmin):
    add_form = CustomUserCreationForm
    form = CustomUserChangeForm
    model = CustomUser
    list_display = ["username", "email", "is_staff"]
    fieldsets = UserAdmin.fieldsets + (
        ("Personal info", {"fields": ("date_of_birth", "phone_number", "city", "state")}),
        ("Job search", {"fields": ("home_location", "search_radius", "location_weight")}),
        ("Links", {"fields": ("linkedin_url", "github_url", "portfolio_url")}),
        ("Education", {"fields": ("school", "degree", "major", "graduation_year")}),
        (
            "Work",
            {"fields": ("current_job_title", "years_of_experience", "summary", "skills")},
        ),
        ("Resume", {"fields": ("resume", "resume_text", "resume_uploaded_at")}),
    )


admin.site.register(CustomUser, CustomUserAdmin)
