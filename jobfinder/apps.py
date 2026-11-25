import os

from django.apps import AppConfig


class JobfinderConfig(AppConfig):
    name = "jobfinder"

    def ready(self):
        from django.db.models.signals import post_migrate, post_save

        from . import fulltext
        from .matching.index import mark_changed

        # Edits in admin. (The fetcher saves in bulk, which sends no signals; it calls
        # mark_changed itself.)
        post_save.connect(mark_changed, sender="jobfinder.JobPosting", dispatch_uid="match-index")
        post_migrate.connect(fulltext.ensure, sender=self, dispatch_uid="fulltext")

        if os.environ.get("RUN_MAIN") == "true":  # the development server (the .exe does its own)
            from . import warmup

            warmup.start()
