"""
URL configuration for django_project project.

/accounts/   -> signup (accounts app) + Django's built-in login/logout/password views
/admin/      -> Django admin (team adds/edits/hides postings)
/            -> jobfinder app (home, job detail, tracker)
"""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.urls")),
    path("accounts/", include("django.contrib.auth.urls")),
    path("", include("jobfinder.urls")),
    path("documents/", include("documents.urls")),
]
