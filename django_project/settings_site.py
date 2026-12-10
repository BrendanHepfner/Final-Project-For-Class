"""Settings for the download website only (the public page people get the app from).

It is part of this project but runs on its own: no accounts, no jobs, no database. Just the
page in downloadsite/ with links to the files GitHub Actions builds. See DEPLOY.md.

Try it on your computer:
    $env:DEBUG = "1"
    .venv\\Scripts\\python.exe manage.py runserver 8002 --settings=django_project.settings_site
"""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("DEBUG") == "1"
# The site keeps no logins or cookies, so a new random key each start is fine if none is set.
SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_urlsafe(50)

# Render tells us the site's address in RENDER_EXTERNAL_HOSTNAME. For another host (or your
# own domain), set ALLOWED_HOSTS to the names separated by commas.
ALLOWED_HOSTS = ["127.0.0.1", "localhost"] + [
    host.strip()
    for host in [os.environ.get("RENDER_EXTERNAL_HOSTNAME", ""), *os.environ.get("ALLOWED_HOSTS", "").split(",")]
    if host.strip()
]

INSTALLED_APPS = ["django.contrib.staticfiles", "downloadsite"]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serves the CSS, fonts and icons
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "django_project.site_urls"
WSGI_APPLICATION = "django_project.wsgi.application"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": []},
}]
DATABASES = {}

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles_site"
# The same font, icons and logo as the app.
STATICFILES_DIRS = [("vendor", BASE_DIR / "static" / "vendor"), ("icons", BASE_DIR / "static" / "icons")]

# The GitHub repository whose latest release holds the downloads. It must be public.
DOWNLOAD_REPO = os.environ.get("DOWNLOAD_REPO", "BrendanHepfner/Final-Project-For-Class")
