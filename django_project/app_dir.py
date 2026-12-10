"""Where the desktop app keeps its files (database, resumes, log). Used by launcher.py and
settings_exe.py."""
import os
import sys
from pathlib import Path


def app_dir(source_folder):
    """UMJOBHELPER_APP_DIR if set (for testing). In the built program: next to it on Windows
    and Linux; on a Mac in ~/Library/Application Support/UMJobHelper, because a Mac app can't
    write inside itself. From source: `source_folder`."""
    override = os.environ.get("UMJOBHELPER_APP_DIR")
    if override:
        return Path(override)
    if not getattr(sys, "frozen", False):
        return Path(source_folder)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "UMJobHelper"
    return Path(sys.executable).parent
