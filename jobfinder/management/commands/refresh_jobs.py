"""python manage.py refresh_jobs  - download fresh postings into the database.

    python manage.py refresh_jobs                 # boards older than BOARD_CACHE_HOURS + Remotive + GitHub lists
    python manage.py refresh_jobs --force         # every board, even fresh ones
    python manage.py refresh_jobs --board discord # just one board (by slug)
    python manage.py refresh_jobs --query "data analyst" --location Denver
                                                  # also ask Adzuna/USAJOBS/JSearch/Glassdoor, if set up
"""
from django.core.management.base import BaseCommand, CommandError

from jobfinder import scraper
from jobfinder.models import CompanyBoard, JobPosting
from jobfinder.scraper import worker


class Command(BaseCommand):
    help = "Download job postings from company boards and job APIs into the database."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Refresh boards even if fresh.")
        parser.add_argument("--board", action="append", metavar="SLUG",
                            help="Only refresh this board (repeatable).")
        parser.add_argument("--query", help="Also run a keyword search on the keyed APIs.")
        parser.add_argument("--location", default="", help="Location for --query.")

    def handle(self, *args, **opts):
        worker.exit_with_parent()  # only when the server started this
        added = scraper.sync_companies_file()
        if added:
            self.stdout.write(f"Added {added} companies from companies.json.")

        if opts["board"]:
            boards = list(CompanyBoard.objects.filter(slug__in=opts["board"]))
            if not boards:
                raise CommandError(f"No board with slug {', '.join(opts['board'])}.")
            self.stdout.write(f"Refreshing {len(boards)} board(s)...")
            summary = scraper.refresh_boards(boards=boards, report=self.stdout.write)
        else:
            self.stdout.write("Refreshing company boards, Remotive and GitHub job lists...")
            summary = scraper.refresh_all(force=opts["force"], report=self.stdout.write)

        self.stdout.write(self.style.SUCCESS(
            f"Boards: {summary['boards']} checked, {summary['failed']} failed. "
            f"Postings: {summary['created']} new, {summary['updated']} changed, "
            f"{summary['closed']} closed. "
            f"{summary.get('duplicates', 0)} duplicates hidden from search."
        ))

        if opts["query"]:
            status = scraper.search_keyword_sources(opts["query"], opts["location"], force=True)
            if not status:
                self.stdout.write("No keyword APIs configured (see JOB_FETCH in settings.py / JOB_DATA.md).")
            for source, result in status.items():
                self.stdout.write(f"  {source}: {result}")

        open_count = JobPosting.objects.filter(is_active=True).count()
        self.stdout.write(f"{open_count} open postings in the database.")
