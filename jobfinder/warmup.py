"""Load what the first pages need before anyone asks: the match index, the autofill lists and
the templates (and, when there are no jobs yet, start downloading them). The .exe does this behind its splash screen; the development server does it on
a thread when it starts.
"""
import logging
import threading

from django.db import close_old_connections, connection

log = logging.getLogger("jobfinder")

TEMPLATES = ("jobfinder/home.html", "jobfinder/search_jobs.html", "jobfinder/_result_card.html",
             "jobfinder/job_detail.html")


def warm():
    """Never fails: whatever isn't ready yet is loaded by the first page that needs it."""
    try:
        close_old_connections()
        from django.template.loader import get_template

        from . import matching, scraper, views

        scraper.start_first_download()  # a new install: have jobs there before anyone searches
        for name in TEMPLATES:
            get_template(name)
        matching.semantic.get_model()  # half a second; before the index, which checks for it
        matching.get_index()
        for field in views.SUGGESTION_MIN_CHARS:
            views._all_suggestions(field)
    except Exception:
        log.info("warm-up stopped early", exc_info=True)  # for example, no database yet
    finally:
        connection.close()  # this thread's own DB connection


def start():
    thread = threading.Thread(target=warm, name="warm-up", daemon=True)
    thread.start()
    return thread
