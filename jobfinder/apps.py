from django.apps import AppConfig


class JobfinderConfig(AppConfig):
    name = "jobfinder"

    def ready(self):
        from django.db.models.signals import post_save

        from .matching.index import mark_changed

        # Edits in admin. (The fetcher saves in bulk, which sends no signals; it calls
        # mark_changed itself.)
        post_save.connect(mark_changed, sender="jobfinder.JobPosting", dispatch_uid="match-index")
