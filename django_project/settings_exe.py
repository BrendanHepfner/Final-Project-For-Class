"""Settings used only by the .exe build. Everything else comes from settings.py."""
import sys
from pathlib import Path

from .settings import *  # noqa: F401,F403

if getattr(sys, "frozen", False):
    # Keep the database next to the .exe, not inside the temporary bundle folder.
    DATABASES["default"]["NAME"] = Path(sys.executable).parent / "db.sqlite3"  # noqa: F405
