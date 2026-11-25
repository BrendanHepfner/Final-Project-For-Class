"""Settings used only by the .exe build. Everything else comes from settings.py.

The exe runs the app with a real web server (waitress, see launcher.py), not Django's
development server, so this turns debug mode off and lets WhiteNoise serve the CSS,
JavaScript and icons. All of the app's files live next to the .exe:

    UMJobHelper.exe
    db.sqlite3        the database (created on first run), with db.sqlite3-wal and -shm while running
    match_index.npz   saved match index (rebuilt when missing)
    media/            uploaded resumes
    secret_key.txt    this install's private key (created on first run)
    UMJobHelper.log   errors, since the exe has no console window to print them in
"""
import os
import secrets
import sys
from pathlib import Path

from .settings import *  # noqa: F401,F403

FROZEN = getattr(sys, "frozen", False)
# Running from source (python launcher.py) can pretend to be the exe: set
# UMJOBHELPER_APP_DIR to a folder and the data files go there instead.
_APP_DIR_OVERRIDE = os.environ.get("UMJOBHELPER_APP_DIR")
APP_DIR = Path(_APP_DIR_OVERRIDE) if _APP_DIR_OVERRIDE else (Path(sys.executable).parent if FROZEN else BASE_DIR)  # noqa: F405

if FROZEN or _APP_DIR_OVERRIDE:
    # Data goes next to the .exe, not inside the bundle folder that holds the code.
    DATABASES["default"]["NAME"] = APP_DIR / "db.sqlite3"  # noqa: F405
    DATABASES["default"]["OPTIONS"]["init_command"] = sqlite_init_command(APP_DIR)  # noqa: F405
    # Keep each server thread's connection (and what it has cached) open between pages.
    DATABASES["default"]["CONN_MAX_AGE"] = None  # noqa: F405
    MEDIA_ROOT = APP_DIR / "media"

    # Debug mode off: no stack traces in the browser. Only this PC can reach the app.
    DEBUG = False
    ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

    # A different secret key per install, made the first time the app runs. (The key in
    # settings.py is public in the repository, so it is not used here.)
    _key_file = APP_DIR / "secret_key.txt"
    if not _key_file.exists():
        _key_file.write_text(secrets.token_urlsafe(64), encoding="utf-8")
    SECRET_KEY = _key_file.read_text(encoding="utf-8").strip()

    # WhiteNoise serves /static/ (our CSS, JS, icons and the admin's) straight from the app.
    MIDDLEWARE = list(MIDDLEWARE)  # noqa: F405
    MIDDLEWARE.insert(MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1,
                      "whitenoise.middleware.WhiteNoiseMiddleware")
    WHITENOISE_USE_FINDERS = True

    # Files in static/vendor/ have their version in the folder name and never change, so the
    # browser may keep them forever. (Upgrading a library means a new folder, so a new URL.)
    def WHITENOISE_IMMUTABLE_FILE_TEST(path, url):
        return "/vendor/" in url and not url.startswith("/static/admin/")

    # Errors go to a log file (there is no console to show them).
    LOGGING = {
        "version": 1,
        "disable_existing_loggers": False,
        "handlers": {"file": {"class": "logging.FileHandler", "filename": str(APP_DIR / "UMJobHelper.log"),
                              "encoding": "utf-8"}},
        "root": {"handlers": ["file"], "level": "WARNING"},
    }
