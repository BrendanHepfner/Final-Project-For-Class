"""Addresses on the download website (see settings_site.py)."""
from django.urls import path

from downloadsite import views

urlpatterns = [path("", views.home, name="download_home")]
