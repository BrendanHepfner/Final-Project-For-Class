"""Entry point for the PyInstaller build: starts the Django server and opens the browser."""
import os
import sys
import threading
import webbrowser

from django.core.management import call_command, execute_from_command_line


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "django_project.settings_exe")

    # Run from the folder holding the .exe so db.sqlite3 and resumes/ live beside it.
    if getattr(sys, "frozen", False):
        os.chdir(os.path.dirname(sys.executable))

    import django

    django.setup()
    call_command("migrate", interactive=False, verbosity=0)  # creates db.sqlite3 on first run

    threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:8000/")).start()
    execute_from_command_line([sys.argv[0], "runserver", "127.0.0.1:8000", "--noreload"])


if __name__ == "__main__":
    main()
