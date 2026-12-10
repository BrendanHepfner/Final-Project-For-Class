import os
from datetime import date, timedelta
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import fulltext, scraper
from .models import CompanyBoard, JobFetchLog, JobPosting
from .scraper import background, enrich, sources
from .scraper.store import save_jobs

# Tests never touch the network: background refresh is off and keyed APIs have no keys.
NO_FETCH = {"AUTO_REFRESH": False, "ENABLE_REMOTIVE": False, "GITHUB_LISTS": []}
REAL_FETCH_GITHUB = sources.fetch_github_list


def reset_refresh():
    scraper.refresh._process = scraper.refresh._thread = scraper.refresh._started = None


def job(n, **extra):
    """A normalized job dict like the ones sources.py returns."""
    return {
        "external_id": f"greenhouse:acme:{n}", "source": "greenhouse", "company": "Acme",
        "title": f"Software Engineer {n}", "location": "Denver, CO",
        "apply_url": f"https://example.com/jobs/{n}", "description": "Build things.",
        "date_posted": date(2026, 11, 1), **extra,
    }


class ParserTests(TestCase):
    def setUp(self):
        self.board = CompanyBoard(name="Acme", ats="greenhouse", slug="acme", industry="Tech")

    def test_greenhouse(self):
        data = {"jobs": [{
            "id": 7, "title": "Robotics Intern", "location": {"name": "Austin, TX"},
            "absolute_url": "https://boards.greenhouse.io/acme/jobs/7",
            "first_published": "2026-11-02T09:00:00-05:00",
            "content": "&lt;p&gt;Pay: $40 - $50 per hour&lt;/p&gt;",
        }]}
        [j] = sources._greenhouse(self.board, data)
        self.assertEqual(j["external_id"], "greenhouse:acme:7")
        self.assertEqual(j["date_posted"], date(2026, 11, 2))
        self.assertEqual(j["description"], "Pay: $40 - $50 per hour")
        self.assertEqual(j["industry"], "Tech")

    def test_lever_hourly_pay_is_yearly(self):
        data = [{
            "id": "abc", "text": "Technician", "hostedUrl": "https://jobs.lever.co/acme/abc",
            "createdAt": 1793000000000, "categories": {"location": "Remote", "commitment": "Part-time"},
            "descriptionPlain": "Fix robots.", "salaryRange": {"min": 20, "max": 25, "interval": "per-hour-wage"},
            "workplaceType": "remote",
        }]
        [j] = sources._lever(self.board, data)
        self.assertEqual((j["salary_min"], j["salary_max"]), (41600, 52000))
        self.assertEqual(j["employment_type"], "Part-time")

    def test_ashby_skips_unlisted(self):
        data = {"jobs": [
            {"id": "1", "title": "A", "jobUrl": "https://x/1", "isListed": True, "isRemote": True},
            {"id": "2", "title": "B", "jobUrl": "https://x/2", "isListed": False},
        ]}
        self.assertEqual([j["title"] for j in sources._ashby(self.board, data)], ["A"])


class EnrichTests(TestCase):
    def test_salary_years_level_and_type(self):
        j = enrich.enrich({
            "title": "Senior Data Engineer", "location": "New York, NY (Hybrid)",
            "description": "5+ years of experience. Bachelor's degree required. $150,000 - $180,000 a year.",
        })
        self.assertEqual((j["salary_min"], j["salary_max"]), (150000, 180000))
        self.assertEqual(j["min_years_experience"], 5)
        self.assertEqual(j["experience_level"], "senior")
        self.assertEqual((j["degree"], j["degree_required"]), ("bachelor", True))
        self.assertEqual(j["work_arrangement"], "hybrid")
        self.assertEqual(j["job_type"], "full_time")

    def test_intern_and_clearance(self):
        j = enrich.enrich({"title": "Summer 2027 Intern", "description": "Must have TS/SCI."})
        self.assertEqual(j["job_type"], "internship")
        self.assertEqual(j["experience_level"], "intern")
        self.assertEqual(j["clearance"], "TS/SCI")


@override_settings(JOB_FETCH=NO_FETCH)
class StoreAndRefreshTests(TestCase):
    def setUp(self):
        self.board = CompanyBoard.objects.create(name="Acme", ats="greenhouse", slug="acme")

    def test_save_creates_then_updates(self):
        self.assertEqual(save_jobs([job(1), job(2)], board=self.board), (2, 0))
        self.assertEqual(save_jobs([job(1, title="Staff Engineer"), job(2)], board=self.board), (0, 1))
        posting = JobPosting.objects.get(external_id="greenhouse:acme:1")
        self.assertEqual(posting.title, "Staff Engineer")
        self.assertEqual(posting.experience_level, "senior")
        self.assertEqual(posting.board, self.board)

    def test_refresh_hides_closed_postings_and_keeps_them(self):
        with mock.patch.object(sources, "fetch_board", return_value=[job(1), job(2)]):
            scraper.refresh_boards(boards=[self.board])
        with mock.patch.object(sources, "fetch_board", return_value=[job(1)]):
            summary = scraper.refresh_boards(boards=[self.board])
        self.assertEqual(summary["closed"], 1)
        self.assertFalse(JobPosting.objects.get(external_id="greenhouse:acme:2").is_active)
        self.board.refresh_from_db()
        self.assertEqual(self.board.job_count, 1)
        self.assertIsNotNone(self.board.last_fetched)

    def test_failed_board_is_recorded(self):
        with mock.patch.object(sources, "fetch_board", side_effect=RuntimeError("404")):
            summary = scraper.refresh_boards(boards=[self.board])
        self.assertEqual(summary["failed"], 1)
        self.board.refresh_from_db()
        self.assertIn("404", self.board.last_error)

    def test_only_stale_boards_refresh(self):
        self.board.last_fetched = timezone.now()
        self.board.save()
        with mock.patch.object(sources, "fetch_board") as fetch:
            scraper.refresh_boards()
        fetch.assert_not_called()

    def test_management_command(self):
        out = StringIO()
        with mock.patch.object(sources, "fetch_board", return_value=[job(1)]):
            call_command("refresh_jobs", "--board", "acme", stdout=out)
        self.assertIn("1 new", out.getvalue())
        self.assertTrue(JobPosting.objects.filter(external_id="greenhouse:acme:1").exists())


@override_settings(JOB_FETCH={**NO_FETCH, "ADZUNA_APP_ID": "id", "ADZUNA_APP_KEY": "key"})
class KeywordSearchTests(TestCase):
    def test_results_saved_and_cached(self):
        found = [job(9, external_id="adzuna:9", source="adzuna")]
        with mock.patch.dict(sources.KEYWORD_SOURCES,
                             {"adzuna": (mock.Mock(return_value=found), ("ADZUNA_APP_ID",))}):
            first = scraper.search_keyword_sources("Engineer", "Denver")
            second = scraper.search_keyword_sources("engineer ", "denver")
            fetch = sources.KEYWORD_SOURCES["adzuna"][0]
        self.assertEqual(first, {"adzuna": "1 postings"})
        self.assertEqual(second, {"adzuna": "cached"})
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(JobPosting.objects.filter(external_id="adzuna:9", source="adzuna").exists())
        self.assertEqual(JobFetchLog.objects.get().query, "engineer")


@override_settings(JOB_FETCH=NO_FETCH)
class FullTextTests(TestCase):
    def search(self, q):
        r = self.client.get(reverse("jobfinder:search_jobs"), {"q": q})
        return {j.title for j in r.context["page_obj"]}

    def setUp(self):
        save_jobs([job(1, title="Data Internship", description="SQL, C++ and node.js."),
                   job(2, title="Network Technician", description="Maintain the .NET stack. Résumé needed."),
                   job(3, title="Net Maker", description="Knots; 100% hand_made co-op.")])

    def test_words(self):
        self.assertEqual(self.search("intern"), {"Data Internship"})  # the start of a word
        self.assertEqual(self.search("INTERN, sql"), {"Data Internship"})  # every word, any field
        self.assertEqual(self.search("intern knots"), set())
        self.assertEqual(self.search("acme"), {"Data Internship", "Network Technician", "Net Maker"})
        self.assertEqual(self.search("resume"), {"Network Technician"})

    def test_punctuation(self):
        self.assertEqual(self.search("c++"), {"Data Internship"})
        self.assertEqual(self.search("node.js"), {"Data Internship"})
        self.assertEqual(self.search(".net"), {"Network Technician"})  # not "Net Maker"
        self.assertEqual(self.search("co-op"), {"Net Maker"})
        self.assertEqual(self.search("hand_made"), {"Net Maker"})
        self.assertEqual(self.search("100%"), {"Net Maker"})
        for q in ('"', "'", "*", "AND", "title:", "a OR b", "NEAR(", "^x", "-", '"sql" "c++"', "\x00"):
            self.search(q)  # FTS5 syntax is only text
        self.assertEqual(self.search("&"), set())

    def test_follows_every_kind_of_write(self):
        pk = JobPosting.objects.get(title="Data Internship").pk
        JobPosting.objects.filter(pk=pk).update(title="Zookeeper")
        self.assertEqual((self.search("zookeeper"), self.search("internship")), ({"Zookeeper"}, set()))
        save_jobs([job(1, title="Beekeeper")])
        self.assertEqual((self.search("beekeeper"), self.search("zookeeper")), ({"Beekeeper"}, set()))
        JobPosting.objects.filter(pk=pk).delete()
        self.assertEqual(self.search("beekeeper"), set())

    def test_lost_triggers_are_restored(self):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("DROP TRIGGER jobfinder_fts_insert")
            save_jobs([job(8, title="Astronaut")])
            self.assertEqual(self.search("astronaut"), set())
            fulltext.ensure()
            self.assertEqual(self.search("astronaut"), {"Astronaut"})
            save_jobs([job(9, title="Cosmonaut")])
            self.assertEqual(self.search("cosmonaut"), {"Cosmonaut"})
            cursor.execute("INSERT INTO jobfinder_fts(jobfinder_fts, rank) VALUES ('integrity-check', 1)")

    def test_card_queries_do_not_load_long_text(self):
        # COUNT(*), this page's ids, this page's cards.
        with self.assertNumQueries(3) as queries:
            self.client.get(reverse("jobfinder:search_jobs"))
        self.assertFalse([q["sql"] for q in queries if '"description"' in q["sql"] or "raw_data" in q["sql"]])


@override_settings(JOB_FETCH=NO_FETCH)
class SearchViewTests(TestCase):
    def setUp(self):
        save_jobs([job(1), job(2, title="Data Science Intern")])
        JobPosting.objects.create(title="Hidden", company="Acme", apply_url="https://x", is_active=False)

    def test_fetched_postings_are_searchable(self):
        r = self.client.get(reverse("jobfinder:search_jobs"), {"q": "intern"})
        self.assertEqual([j.title for j in r.context["page_obj"]], ["Data Science Intern"])
        self.assertContains(r, "<strong>Data Science Intern</strong>", html=False)

    def test_level_filter_and_hidden_postings(self):
        r = self.client.get(reverse("jobfinder:search_jobs"), {"level": "intern"})
        self.assertEqual([j.title for j in r.context["page_obj"]], ["Data Science Intern"])
        r = self.client.get(reverse("jobfinder:search_jobs"))
        self.assertNotContains(r, "Hidden")

    def test_pagination(self):
        save_jobs([job(n) for n in range(10, 40)])
        r = self.client.get(reverse("jobfinder:search_jobs"), {"page": 2})
        self.assertEqual(r.context["page_obj"].number, 2)
        self.assertContains(r, 'value="2" min="1" max="2"')  # the page box
        self.assertContains(r, "of 2</span>")

    def test_page_jump_keeps_the_search(self):
        """The page box submits the current search and filters along with the typed page."""
        save_jobs([job(n) for n in range(10, 70)])
        r = self.client.get(
            reverse("jobfinder:search_jobs"),
            {"job_type": ["full_time", "part_time"], "sort": "title", "page": 2},
        )
        self.assertContains(r, '<input type="hidden" name="job_type" value="full_time">', html=True)
        self.assertContains(r, '<input type="hidden" name="job_type" value="part_time">', html=True)
        self.assertContains(r, '<input type="hidden" name="sort" value="title">', html=True)
        # The old page number isn't sent twice; only the typed one is.
        self.assertNotContains(r, '<input type="hidden" name="page" value="2">', html=True)

    def test_typed_page_out_of_range(self):
        """A typed page past the end shows the last page; nonsense shows the first."""
        save_jobs([job(n) for n in range(10, 70)])
        url = reverse("jobfinder:search_jobs")
        self.assertEqual(self.client.get(url, {"page": 999}).context["page_obj"].number, 3)
        self.assertEqual(self.client.get(url, {"page": "abc"}).context["page_obj"].number, 1)

    def test_salary_sort(self):
        """Highest pay first, by the top of the range or the only figure; no salary goes last."""
        save_jobs([job(n) for n in range(1, 5)])
        pay = {  # external_id number -> (salary_min, salary_max)
            1: (None, None),        # no salary listed
            2: (60000, 80000),      # sorts as 80k
            3: (90000, None),       # only a minimum: sorts as 90k
            4: (50000, 120000),     # sorts as 120k
        }
        for n, (low, high) in pay.items():
            JobPosting.objects.filter(external_id=f"greenhouse:acme:{n}").update(
                salary_min=low, salary_max=high
            )
        r = self.client.get(reverse("jobfinder:search_jobs"), {"sort": "salary"})
        titles = [j.title for j in r.context["page_obj"]]
        self.assertEqual(titles, [f"Software Engineer {n}" for n in (4, 3, 2, 1)])
        self.assertContains(r, "Highest salary")

    def test_background_refresh_starts_when_stale(self):
        self.addCleanup(reset_refresh)
        CompanyBoard.objects.create(name="Acme", ats="greenhouse", slug="acme")
        with override_settings(JOB_FETCH={**NO_FETCH, "AUTO_REFRESH": True}), \
                mock.patch("threading.Thread") as thread:
            thread.return_value.is_alive.return_value = True
            r = self.client.get(reverse("jobfinder:search_jobs"))
        thread.return_value.start.assert_called_once()
        self.assertTrue(r.context["refreshing"])

    def test_new_companies_in_the_file_are_added_to_an_existing_database(self):
        """The file used to be read only when the database had no boards at all, so companies
        added to companies.json later never reached anyone who already had a database."""
        import json
        import tempfile
        from pathlib import Path

        self.addCleanup(reset_refresh)
        self.addCleanup(setattr, scraper.refresh, "_companies_stamp", None)
        CompanyBoard.objects.create(name="Acme", ats="greenhouse", slug="acme")  # an existing database
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "companies.json"
            file.write_text(json.dumps([
                {"name": "Acme", "ats": "greenhouse", "slug": "acme"},
                {"name": "Newco", "ats": "lever", "slug": "newco"},
            ]), encoding="utf-8")
            scraper.refresh._companies_stamp = None
            with override_settings(JOB_FETCH={**NO_FETCH, "AUTO_REFRESH": True}),                     mock.patch.object(scraper.refresh, "COMPANIES_FILE", file),                     mock.patch("threading.Thread"):
                self.client.get(reverse("jobfinder:search_jobs"))
        self.assertTrue(CompanyBoard.objects.filter(slug="newco").exists())

    def test_background_refresh_is_a_process(self):
        self.addCleanup(reset_refresh)
        CompanyBoard.objects.create(name="Acme", ats="greenhouse", slug="acme")
        url = reverse("jobfinder:search_jobs")
        with override_settings(JOB_FETCH={**NO_FETCH, "AUTO_REFRESH": True}), \
                mock.patch.object(scraper.refresh.connection, "is_in_memory_db", return_value=False), \
                mock.patch("subprocess.Popen") as popen:
            popen.return_value.poll.return_value = None  # running
            self.assertTrue(self.client.get(url).context["refreshing"])
            r = self.client.get(url)
            self.assertTrue(r.context["refreshing"])
            # The page asks how the refresh is going, and is told when it's done.
            updates = self.client.get(r.context["updates_url"]).json()
            self.assertEqual((updates["running"], updates["refreshing"], updates["refreshed"]), (True, True, False))
            self.assertEqual(updates["postings"], 2)
            popen.assert_called_once()
            self.assertEqual(popen.call_args.args[0][-1], "refresh_jobs")
            self.assertEqual(popen.call_args.kwargs["env"]["UMJOBHELPER_PARENT_PID"], str(os.getpid()))
            popen.return_value.poll.return_value = 1  # failed: not started again right away
            updates = self.client.get(r.context["updates_url"]).json()
            self.assertEqual((updates["running"], updates["refreshing"], updates["refreshed"]), (False, False, True))
            self.assertFalse(self.client.get(url).context["refreshing"])
            popen.assert_called_once()
            scraper.refresh._started -= timedelta(minutes=scraper.refresh.RESTART_MINUTES)
            self.client.get(url)
            self.assertEqual(popen.call_count, 2)

    def test_warm_up(self):
        from . import warmup

        with mock.patch.object(warmup.connection, "close"):  # it is the test's own connection here
            with self.assertNoLogs("jobfinder", "INFO"):
                warmup.warm()


# ---------------------------------------------------------------- companies, Glassdoor, users

from decimal import Decimal  # noqa: E402

from django.contrib.auth import get_user_model  # noqa: E402

from .models import Company, UserCompanySite, company_key  # noqa: E402
from .scraper import glassdoor, sites  # noqa: E402
from .scraper.conf import resolve_keys  # noqa: E402


@override_settings(JOB_FETCH=NO_FETCH)
class SuggestionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        save_jobs([
            job(1, title="Software Engineer", location="Denver, CO"),
            job(2, title="Senior Software Engineer", location="Remote - Denver"),
            job(3, title="Nurse", location="Boulder, CO"),
            job(4, title="Software Tester", location="Golden, CO",
                expires_at=timezone.localdate() - timedelta(days=1)),
        ])

    def ask(self, field, q):
        return self.client.get(reverse("jobfinder:search_suggestions"), {"field": field, "q": q})

    def test_titles_that_start_with_the_text_come_first(self):
        # Expired postings ("Software Tester") are never suggested.
        self.assertEqual(self.ask("title", "soft").json()["results"],
                         ["Software Engineer", "Senior Software Engineer"])

    def test_remote_locations_are_not_suggested(self):
        self.assertEqual(self.ask("location", "denver").json()["results"], ["Denver, CO"])

    def test_every_typed_word_must_match_but_not_in_order(self):
        save_jobs([job(5, title="Software Engineering Intern"), job(6, title="Marketing Intern")])
        self.assertEqual(self.ask("title", "software intern").json()["results"],
                         ["Software Engineering Intern"])
        self.assertEqual(self.ask("title", "  ENGINEER   senior ").json()["results"],
                         ["Senior Software Engineer"])
        self.assertEqual(self.ask("title", "software nurse").json()["results"], [])

    def test_at_most_ten_closest_titles(self):
        save_jobs([job(10 + n, title=f"Data Analyst {'I' * n}") for n in range(1, 13)]
                  + [job(30, title="Senior Data Analyst"), job(31, title="Big Data Analyst Lead")])
        results = self.ask("title", "data analyst").json()["results"]
        self.assertEqual(len(results), 10)
        # Starts with the typed text, shortest first; titles that only contain it come after.
        self.assertEqual(results[:3], ["Data Analyst I", "Data Analyst II", "Data Analyst III"])
        self.assertNotIn("Senior Data Analyst", results)

    def test_short_text_and_unknown_field(self):
        self.assertEqual(self.ask("title", "s").json()["results"], [])
        self.assertEqual(self.ask("location", "de").json()["results"], [])
        self.assertEqual(self.ask("description", "build").status_code, 400)


class FakeResponse:
    def __init__(self, data, status=200, url="https://example.com", text=""):
        self._data, self.status_code, self.url, self.text = data, status, url, text
        self.ok = status < 400

    def json(self):
        return self._data

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"HTTP {self.status_code}")


GLASSDOOR_DETAILS = {
    "id": 9079, "name": "Acme", "link": "https://www.glassdoor.com/Overview/acme.htm",
    "website": "https://acme.example", "logo": "https://img.example/acme.png",
    "headquarters": "Denver, CO", "size": "1001 to 5000 Employees", "founded_year": 1999,
    "industry": {"id": 1, "name": "Software"}, "ceo": {"name": "Wile E."},
    "counts": {"reviews": 1234},
    "ratings": {"overall": 4.26, "work_life_balance": 3.9, "career_opportunities": 4.0,
                "recommend_to_friend_rate": 0.81, "ceo_approval_rate": 92},
}


@override_settings(JOB_FETCH=NO_FETCH)
class CompanyTests(TestCase):
    def test_company_key(self):
        self.assertEqual(company_key("Stripe, Inc."), company_key("stripe"))
        self.assertEqual(company_key("The Boeing Company"), "boeing")

    def test_postings_link_to_one_company_and_keep_raw_data(self):
        save_jobs([job(1, raw_data={"id": 1, "metadata": ["x"]}), job(2, company="Acme, Inc.")])
        self.assertEqual(Company.objects.count(), 1)
        self.assertEqual(Company.objects.get().postings.count(), 2)
        posting = JobPosting.objects.get(external_id="greenhouse:acme:1")
        self.assertEqual(posting.raw_data["metadata"], ["x"])
        # A raw-only change is saved without counting as a content update.
        self.assertEqual(save_jobs([job(1, raw_data={"id": 1, "metadata": ["y"]})]), (0, 0))
        posting.refresh_from_db()
        self.assertEqual(posting.raw_data["metadata"], ["y"])

    def test_listing_employer_info_fills_company(self):
        save_jobs([job(1, employer_info={"rating": Decimal("4.1"), "logo_url": "https://l.example/a.png"})])
        company = Company.objects.get()
        self.assertEqual((company.rating, company.logo_url), (Decimal("4.1"), "https://l.example/a.png"))


class GlassdoorParsingTests(TestCase):
    def test_details_fields(self):
        f = glassdoor.details_fields(GLASSDOOR_DETAILS)
        self.assertEqual(f["rating"], Decimal("4.3"))
        self.assertEqual(f["rating_work_life_balance"], Decimal("3.9"))
        self.assertEqual((f["recommend_to_friend_rate"], f["ceo_approval_rate"]), (81, 92))
        self.assertEqual((f["industry"], f["founded_year"], f["reviews_count"]), ("Software", 1999, 1234))
        self.assertEqual(f["glassdoor_data"]["id"], 9079)

    def test_job_search(self):
        http = mock.Mock()
        http.get.return_value = FakeResponse({"jobs": [{
            "id": 555, "title": "Data Analyst", "link": "https://www.glassdoor.com/job-listing/555",
            "company": {"id": 9079, "name": "Acme", "rating": 4.2, "link": "https://gd/acme"},
            "location": {"name": "Denver, CO"}, "posted_days_ago": 2, "snippet": "SQL and Python.",
            "salary": {"min": 30, "max": 40, "currency": "USD", "period": "HOURLY"},
        }]})
        [j] = sources.fetch_glassdoor(http, "data analyst", "Denver", {"GLASSDOOR_API_URL": "http://gd:8000"})
        self.assertEqual(http.get.call_args.args[0], "http://gd:8000/jobs/search")
        self.assertEqual(j["external_id"], "glassdoor:555")
        self.assertEqual((j["salary_min"], j["salary_max"]), (62400, 83200))
        self.assertEqual(j["date_posted"], timezone.localdate() - timedelta(days=2))
        self.assertEqual(j["employer_info"]["rating"], Decimal("4.2"))

    def test_rapidapi_headers(self):
        url, headers = glassdoor.base({"GLASSDOOR_RAPIDAPI_KEY": "k"})
        self.assertTrue(url.startswith("https://"))
        self.assertEqual(headers["X-RapidAPI-Key"], "k")
        self.assertEqual(glassdoor.base({}), (None, None))


@override_settings(JOB_FETCH={**NO_FETCH, "GLASSDOOR_API_URL": "http://gd:8000"})
class RatingTests(TestCase):
    def setUp(self):
        save_jobs([job(1)])
        self.details = mock.patch.object(
            glassdoor, "company_details", return_value=glassdoor.details_fields(GLASSDOOR_DETAILS))
        # Run background lookups right away instead of on a thread.
        spawn = mock.patch.object(background, "_spawn", lambda work: work())
        spawn.start()
        self.addCleanup(spawn.stop)

    def test_search_fetches_ratings_for_results_once(self):
        with self.details as details:
            first = self.client.get(reverse("jobfinder:search_jobs"))
            details.assert_not_called()  # the page itself starts nothing
            updates = self.client.get(first.context["updates_url"] + "&start=1").json()
            r = self.client.get(reverse("jobfinder:search_jobs"))
        self.assertFalse(updates["running"])
        self.assertIn("4.3", updates["ratings"][str(Company.objects.get().pk)])
        self.assertContains(first, "data-updates-url")
        self.assertNotContains(r, "data-updates-url")  # nothing left to look up
        self.assertContains(r, "bi-star-fill")
        self.assertContains(r, "4.3")
        self.assertEqual(details.call_count, 1)  # cached on the Company afterwards
        self.assertEqual(Company.objects.get().glassdoor_id, "9079")

    def test_board_refresh_does_not_fetch_ratings(self):
        with self.details as details, mock.patch.object(sources, "fetch_board", return_value=[job(1)]):
            scraper.refresh_all(force=True)
        details.assert_not_called()
        self.assertTrue(JobPosting.objects.filter(board__isnull=False).exists())

    def test_detail_page_shows_company_card(self):
        job_page = JobPosting.objects.get()
        first = self.client.get(job_page.get_absolute_url())
        card_url = reverse("jobfinder:company_card", args=[job_page.pk])
        self.assertContains(first, card_url)
        with self.details:
            card = self.client.get(card_url, {"start": 1}).json()
        self.assertFalse(card["running"])
        self.assertIn("Work/life balance", card["html"])
        r = self.client.get(job_page.get_absolute_url())
        self.assertContains(r, "About Acme")
        self.assertContains(r, "Work/life balance")
        self.assertNotContains(r, card_url)

    def test_pages_do_not_wait_for_glassdoor(self):
        waiting = []
        url = reverse("jobfinder:search_jobs")
        with self.details as details, mock.patch.object(background, "_spawn", waiting.append):
            r = self.client.get(url)
            self.assertEqual(waiting, [])
            for _ in range(2):  # already being looked up the second time: not started twice
                self.client.get(r.context["updates_url"] + "&start=1")
            details.assert_not_called()
            self.assertEqual(len(waiting), 1)
            updates = self.client.get(r.context["updates_url"]).json()
            self.assertEqual((updates["running"], updates["ratings"]), (True, {}))
            card = self.client.get(reverse("jobfinder:company_card", args=[JobPosting.objects.get().pk])).json()
            self.assertEqual(card, {"running": True, "html": ""})
            waiting[0]()
            self.assertEqual(details.call_count, 1)
        updates = self.client.get(r.context["updates_url"]).json()
        self.assertFalse(updates["running"])
        self.assertEqual(len(updates["ratings"]), 1)

    def test_updates_ignores_bad_ids(self):
        r = self.client.get(reverse("jobfinder:search_updates"), {"company": ["x", "-1", "9" * 40]})
        self.assertEqual(r.json(), {"searching": False, "running": False, "added": False, "ratings": {}})

    def test_not_found_is_remembered(self):
        with mock.patch.object(glassdoor, "company_details", return_value=None) as details:
            r = self.client.get(reverse("jobfinder:search_jobs"))
            for _ in range(2):
                self.client.get(r.context["updates_url"] + "&start=1")
        self.assertEqual(details.call_count, 1)
        self.assertEqual(Company.objects.get().glassdoor_error, "Not found on Glassdoor")

    @override_settings(JOB_FETCH=NO_FETCH)
    def test_no_lookups_without_glassdoor(self):
        with self.details as details:
            self.client.get(reverse("jobfinder:search_jobs"))
        details.assert_not_called()


@override_settings(JOB_FETCH={**NO_FETCH, "JSEARCH_API_KEY": "team-key"})
class ApiKeyTests(TestCase):
    def test_keys_come_from_settings(self):
        keys = resolve_keys()
        self.assertEqual(keys["JSEARCH_API_KEY"], "team-key")
        self.assertEqual(keys["ADZUNA_APP_KEY"], "")

    def test_search_passes_the_keys(self):
        with mock.patch.object(scraper, "start_keyword_search", return_value=False) as search:
            self.client.get(reverse("jobfinder:search_updates"), {"q": "nurse", "start": "1"})
        self.assertEqual(search.call_args.kwargs["keys"]["JSEARCH_API_KEY"], "team-key")


@override_settings(JOB_FETCH={**NO_FETCH, "JSEARCH_API_KEY": "team-key"})
class BackgroundSearchTests(TestCase):
    def setUp(self):
        self.url = reverse("jobfinder:search_jobs")
        self.waiting = []
        spawn = mock.patch.object(background, "_spawn", self.waiting.append)
        spawn.start()
        self.addCleanup(spawn.stop)
        self.fetch = mock.Mock(return_value=[job(9, external_id="jsearch:9", source="jsearch", title="Nurse")])
        source = mock.patch.dict(sources.KEYWORD_SOURCES, {"jsearch": (self.fetch, ("JSEARCH_API_KEY",))})
        source.start()
        self.addCleanup(source.stop)

    def visit(self, q):
        """Load the search page, then make its first request for updates, like a browser."""
        r = self.client.get(self.url, {"q": q})
        if r.context["updates_url"]:
            self.client.get(r.context["updates_url"] + "&start=1")
        return r

    def test_page_does_not_wait_and_hears_about_new_postings(self):
        r = self.client.get(self.url, {"q": "Nurse"})
        self.assertEqual(self.waiting, [])  # only loading the page (maybe ahead of time) starts nothing
        r = self.visit("Nurse")
        self.fetch.assert_not_called()
        self.assertContains(r, "Checking other job sites")
        self.visit("nurse ")  # the same search: not started twice
        self.assertEqual(len(self.waiting), 1)
        updates = self.client.get(r.context["updates_url"]).json()
        self.assertEqual((updates["running"], updates["added"]), (True, False))
        self.waiting[0]()
        updates = self.client.get(r.context["updates_url"]).json()
        self.assertEqual((updates["running"], updates["added"]), (False, True))
        r = self.visit("nurse")
        self.assertContains(r, "<strong>Nurse</strong>")
        self.assertNotContains(r, "Checking other job sites")  # cached for 6 hours
        self.assertEqual(len(self.waiting), 1)

    def test_nothing_new(self):
        self.fetch.return_value = []
        r = self.visit("welder")
        self.waiting[0]()
        updates = self.client.get(r.context["updates_url"]).json()
        self.assertEqual((updates["running"], updates["added"]), (False, False))

    def test_failed_source_rests_before_it_is_asked_again(self):
        self.fetch.side_effect = RuntimeError("down")
        self.visit("plumber")
        self.waiting[0]()
        self.visit("plumber")
        self.assertEqual(len(self.waiting), 1)
        JobFetchLog.objects.update(fetched_at=timezone.now() - timedelta(minutes=background.RETRY_MINUTES + 1))
        self.visit("plumber")
        self.assertEqual(len(self.waiting), 2)
        self.waiting[1]()

    def test_a_crash_does_not_leave_the_search_running(self):
        self.visit("crash")
        with mock.patch.object(scraper.refresh, "run_keyword_search", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.waiting[0]()
        self.assertFalse(scraper.keyword_search_status("crash")["running"])


@override_settings(JOB_FETCH=NO_FETCH)
class SaveWithoutReloadTests(TestCase):
    def setUp(self):
        save_jobs([job(1)])
        self.job = JobPosting.objects.get()
        self.user = get_user_model().objects.create_user("saver", password="pw-12345-test")
        self.client.force_login(self.user)

    def post(self, url, **data):
        return self.client.post(url, data, HTTP_ACCEPT="application/json")

    def test_save_and_remove(self):
        save_url = reverse("jobfinder:save_job", args=[self.job.pk])
        data = self.post(save_url, next="/search/?q=x").json()
        application = self.user.applications.get()
        self.assertTrue(data["saved"])
        self.assertEqual(data["counts"]["Saved"], 1)
        remove_url = reverse("jobfinder:application_delete", args=[application.pk])
        self.assertIn(remove_url, data["html"])
        self.assertIn('value="/search/?q=x"', data["html"])  # still works without JavaScript
        self.assertIn("csrfmiddlewaretoken", data["html"])
        data = self.post(remove_url, next="/search/?q=x").json()
        self.assertFalse(data["saved"])
        self.assertIn(save_url, data["html"])
        self.assertEqual(data["counts"]["Saved"], 0)
        self.assertFalse(self.user.applications.exists())
        self.assertNotContains(self.client.get("/search/"), "alert-success")  # no leftover messages

    def test_job_page_button(self):
        url = self.job.get_absolute_url()
        self.assertContains(self.client.get(url), "data-save")
        html = self.post(reverse("jobfinder:save_job", args=[self.job.pk]), view="page").json()["html"]
        self.assertIn("View saved jobs", html)
        self.assertNotIn("<form", html)

    def test_only_pages_loaded_ahead_are_cached(self):
        for url in ("/", "/search/", self.job.get_absolute_url()):
            self.assertIn("no-store", self.client.get(url)["Cache-Control"])
        r = self.client.get(self.job.get_absolute_url(), headers={"X-Purpose": "prefetch"})
        self.assertIn("private", r["Cache-Control"])
        self.assertIn("max-age=30", r["Cache-Control"])
        self.assertNotIn("no-store", r["Cache-Control"])
        self.assertIn("Cookie", r["Vary"])  # never shown to another login

    def test_plain_post_still_redirects(self):
        r = self.client.post(reverse("jobfinder:save_job", args=[self.job.pk]), {"next": "/search/"})
        self.assertRedirects(r, "/search/")

    def test_someone_elses_saved_job(self):
        self.post(reverse("jobfinder:save_job", args=[self.job.pk]))
        pk = self.user.applications.get().pk
        self.client.force_login(get_user_model().objects.create_user("other", password="pw-12345-test"))
        self.assertEqual(self.post(reverse("jobfinder:application_delete", args=[pk])).status_code, 404)


class SiteDetectionTests(TestCase):
    def test_find_in_text(self):
        cases = {
            "https://boards.greenhouse.io/roblox": ("greenhouse", "roblox"),
            '<iframe src="https://boards.greenhouse.io/embed/job_board?for=acme">': ("greenhouse", "acme"),
            "https://jobs.lever.co/palantir/123": ("lever", "palantir"),
            "https://jobs.ashbyhq.com/openai": ("ashby", "openai"),
            "https://careers.smartrecruiters.com/BoschGroup": ("smartrecruiters", "BoschGroup"),
            "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite":
                ("workday", "nvidia/NVIDIAExternalCareerSite"),
        }
        for text, (ats, slug) in cases.items():
            found = sites.find_in_text(text)
            self.assertEqual((found["ats"], found["slug"]), (ats, slug), text)

    def test_guess_slugs(self):
        self.assertEqual(sites.guess_slugs("https://careers.roblox.com/jobs")[0], "roblox")
        self.assertEqual(sites.guess_slugs("https://www.figma.com/careers/")[0], "figma")

    def test_detect_by_guessing(self):
        def get(url, **kwargs):
            if url.startswith("https://careers.roblox.com"):
                return FakeResponse(None, text="<html>no links</html>", url=url)
            if url == "https://boards-api.greenhouse.io/v1/boards/roblox":
                return FakeResponse({"name": "Roblox"})
            return FakeResponse({}, status=404)

        http = mock.Mock()
        http.get.side_effect = get
        found = sites.detect_board(http, "careers.roblox.com")
        self.assertEqual((found["ats"], found["slug"]), ("greenhouse", "roblox"))

    def test_unsupported(self):
        http = mock.Mock()
        http.get.return_value = FakeResponse({}, status=404)
        with self.assertRaises(sites.SiteNotSupported):
            sites.detect_board(http, "https://example.org/careers")

    def test_workday_parser(self):
        board = CompanyBoard(name="NVIDIA", ats="workday", slug="nvidia/Ext", host="nvidia.wd5.myworkdayjobs.com")
        http = mock.Mock()
        http.post.return_value = FakeResponse({"total": 1, "jobPostings": [{
            "title": "GPU Intern", "externalPath": "/job/US-CA/GPU-Intern_JR1", "locationsText": "US, CA",
            "postedOn": "Posted 3 Days Ago"}]})
        [j] = sources.fetch_board(http, board)
        self.assertEqual(j["external_id"], "workday:nvidia/Ext:JR1")
        self.assertEqual(j["apply_url"], "https://nvidia.wd5.myworkdayjobs.com/Ext/job/US-CA/GPU-Intern_JR1")
        self.assertEqual(j["date_posted"], timezone.localdate() - timedelta(days=3))


@override_settings(JOB_FETCH=NO_FETCH)
class CompanySiteViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("griz", password="pw-12345678")
        self.client.force_login(self.user)

    def test_add_and_remove_site(self):
        found = {"ats": "greenhouse", "slug": "roblox", "host": "", "name": "Roblox"}
        rjob = job(1, external_id="greenhouse:roblox:1", company="Roblox")
        with mock.patch.object(sites, "detect_board", return_value=found), \
                mock.patch.object(sources, "fetch_board", return_value=[rjob]):
            r = self.client.post(reverse("jobfinder:add_company_site"), {"url": "careers.roblox.com"}, follow=True)
        self.assertContains(r, "Added Roblox")
        site = UserCompanySite.objects.get(user=self.user)
        self.assertEqual(site.url, "https://careers.roblox.com")
        self.assertTrue(JobPosting.objects.filter(board=site.board, is_active=True).exists())

        self.client.post(reverse("jobfinder:remove_company_site", args=[site.pk]))
        board = CompanyBoard.objects.get(slug="roblox")
        self.assertFalse(board.is_active)
        self.assertFalse(JobPosting.objects.filter(board=board, is_active=True).exists())

    def test_unsupported_site_shows_error(self):
        with mock.patch.object(sites, "detect_board", side_effect=sites.SiteNotSupported("Nope.")):
            r = self.client.post(reverse("jobfinder:add_company_site"), {"url": "example.org"})
        self.assertContains(r, "Nope.")
        self.assertFalse(UserCompanySite.objects.exists())

    def test_cannot_remove_someone_elses_site(self):
        other = get_user_model().objects.create_user("other", password="pw-12345678")
        board = CompanyBoard.objects.create(name="X", ats="lever", slug="x", careers_url="https://x.com")
        site = UserCompanySite.objects.create(user=other, board=board, url="https://x.com")
        r = self.client.post(reverse("jobfinder:remove_company_site", args=[site.pk]))
        self.assertEqual(r.status_code, 404)


class DedupeTests(TestCase):
    """Same title + company, and location/salary where both postings list them."""

    def post(self, n, **extra):
        fields = {"title": "Software Engineer", "company": "Acme", "location": "Denver, CO",
                  "description": "x", "source": "greenhouse", "external_id": f"t:{n}",
                  "date_posted": date(2026, 11, 1)}
        fields.update(extra)
        return JobPosting.objects.create(**fields)

    def dup_of(self, posting):
        posting.refresh_from_db()
        return posting.duplicate_of_id

    def test_normalizing(self):
        from .scraper import dedupe
        self.assertEqual(dedupe.norm_title("Software Engineer, II!"), dedupe.norm_title("software engineer ii"))
        self.assertEqual(dedupe.norm_place("Denver, Colorado, United States"), ("denver", "co"))
        self.assertEqual(dedupe.norm_place("Remote (USA)"), ("remote", "us"))
        self.assertEqual(dedupe.norm_place("United States"), ("us", ""))  # its own place, not a wildcard
        self.assertIsNone(dedupe.norm_place(""))
        self.assertTrue(dedupe.salaries_match((100000, 120000), (102000, 121000)))
        self.assertFalse(dedupe.salaries_match((100000, 120000), (130000, 150000)))

    def test_same_job_from_aggregator_is_hidden_behind_company_board(self):
        board = self.post(1, salary_min=100000, salary_max=120000)
        copy = self.post(2, company="Acme, Inc.", title="software engineer", source="adzuna",
                         location="Denver, Colorado, United States", date_posted=date(2026, 11, 5))
        self.assertEqual(scraper.mark_duplicates(), 1)
        self.assertEqual(self.dup_of(copy), board.pk)  # board copy wins even though older
        self.assertIsNone(self.dup_of(board))

    def test_missing_fields_are_skipped_but_different_values_are_not(self):
        base = self.post(1, salary_min=100000, salary_max=120000)
        no_location = self.post(2, location="")
        other_city = self.post(3, location="Austin, TX")
        other_pay = self.post(4, salary_min=150000, salary_max=170000)
        other_company = self.post(5, company="Globex")
        scraper.mark_duplicates()
        self.assertEqual(self.dup_of(no_location), base.pk)
        self.assertIsNone(self.dup_of(other_city))
        self.assertIsNone(self.dup_of(other_pay))
        self.assertIsNone(self.dup_of(other_company))

    def test_closed_canonical_frees_its_duplicates(self):
        first = self.post(1)
        second = self.post(2, source="jsearch")
        scraper.mark_duplicates()
        self.assertEqual(self.dup_of(second), first.pk)
        JobPosting.objects.filter(pk=first.pk).update(is_active=False)
        scraper.mark_duplicates()
        self.assertIsNone(self.dup_of(second))
        self.assertIsNone(self.dup_of(first))

    @override_settings(JOB_FETCH=NO_FETCH)
    def test_search_shows_one_copy(self):
        self.post(1)
        self.post(2, source="adzuna")
        scraper.mark_duplicates()
        response = self.client.get(reverse("jobfinder:search_jobs"), {"q": "software"})
        self.assertEqual(response.context["page_obj"].paginator.count, 1)


class GitHubListTests(TestCase):
    """SimplifyJobs-style listings.json repos."""

    def listing(self, **extra):
        return {"id": "abc-123", "company_name": "Acme", "title": "Software Engineer",
                "locations": ["Denver, CO", "Remote in USA"], "url": "https://acme.com/apply/1",
                "date_posted": int(timezone.now().timestamp()), "active": True, "is_visible": True,
                "degrees": ["Master's", "Bachelor's"], "category": "Software", "sponsorship": "Other",
                **extra}

    def fetch(self, repo, records):
        with mock.patch.object(sources, "_get_json", return_value=records):
            return REAL_FETCH_GITHUB(None, repo)

    def test_new_grad_listing(self):
        old = self.listing(id="old", date_posted=int(timezone.now().timestamp()) - 400 * 86400)
        closed = self.listing(id="closed", active=False)
        [j] = self.fetch("SimplifyJobs/New-Grad-Positions", [self.listing(), old, closed])
        self.assertEqual(j["external_id"], "github:SimplifyJobs:abc-123")
        self.assertEqual(j["location"], "Denver, CO; Remote in USA")
        self.assertEqual(j["raw_data"]["sponsorship"], "Other")
        save_jobs([j])
        posting = JobPosting.objects.get()
        self.assertEqual(posting.source, "github")
        self.assertEqual(posting.experience_level, "entry")  # plain title, but it's a new-grad list
        self.assertEqual(posting.job_type, "full_time")
        self.assertEqual(posting.degree, "bachelor")

    def test_internship_listing(self):
        [j] = self.fetch("SimplifyJobs/Summer2027-Internships",
                         [self.listing(title="Data Analyst", terms=["Summer 2027"])])
        save_jobs([j])
        posting = JobPosting.objects.get()
        self.assertEqual(posting.experience_level, "intern")
        self.assertEqual(posting.job_type, "internship")

    @override_settings(JOB_FETCH={**NO_FETCH, "GITHUB_LISTS": ["a/one", "b/two"]})
    def test_refresh_closes_dropped_listings_only_when_every_list_loaded(self):
        def fake(http, repo):
            if repo == "b/two":
                raise RuntimeError("down")
            return self.fetch(repo, [self.listing()])

        JobPosting.objects.create(title="Gone", company="X", source="github", external_id="github:a:gone",
                                  last_seen=timezone.now() - timedelta(days=1),
                                  description="")
        with mock.patch.object(sources, "fetch_github_list", side_effect=fake):
            scraper.refresh_github_lists(force=True)
        self.assertTrue(JobPosting.objects.get(external_id="github:a:gone").is_active)  # b/two failed

        with mock.patch.object(sources, "fetch_github_list",
                               side_effect=lambda http, repo: self.fetch(repo, [self.listing()])):
            scraper.refresh_github_lists(force=True)
        self.assertFalse(JobPosting.objects.get(external_id="github:a:gone").is_active)
        self.assertTrue(JobPosting.objects.get(external_id="github:a:abc-123").is_active)


class SqliteSettingsTests(TestCase):
    def test_wal_only_in_local_folders(self):
        from django_project.settings import sqlite_init_command

        env = {"OneDrive": r"C:\Users\me\OneDrive", "OneDriveConsumer": "", "OneDriveCommercial": ""}
        with mock.patch.dict(os.environ, env):
            self.assertIn("WAL", sqlite_init_command(r"C:\Users\me\code"))
            self.assertIn("WAL", sqlite_init_command(r"C:\Users\me\OneDrive-old"))
            self.assertNotIn("WAL", sqlite_init_command(r"C:\Users\me\OneDrive\code"))
            self.assertNotIn("WAL", sqlite_init_command(r"\\server\share\code"))


# ---------------------------------------------------------------- default location (location.py)
#
# Behavior these tests hold the feature to:
#   R1  With a default location and weight "high", search lists jobs in the user's city first,
#       then elsewhere in their state, then the rest, keeping the chosen order within each group.
#   R2  "low" / "medium" move a city job up 10 / 50 places and a state job half as far; when
#       sorted by best match they add 5 / 15 match points instead. No job is dropped.
#   R3  Weight "off", no location, a logged-out visitor, or a location typed in the search box
#       leave the order alone (the typed location filters, as before).
#   R4  Location and weight can be set at signup (optional; default "" and "high") and changed
#       from the profile or search page (POST, logged in); bad input changes nothing.
#   R5  Result cards say "Near you" for the city and "In <State>" for the state.
#   R6  Matching is by whole words; a state abbreviation only in capitals; no location never matches.

from django.contrib.auth.models import AnonymousUser  # noqa: E402
from django.test import SimpleTestCase  # noqa: E402

from accounts.models import LocationWeight  # noqa: E402

from .location import CITY, STATE, Nearby, parse  # noqa: E402


class LocationParsingTests(SimpleTestCase):
    """R6: reading a typed location and matching postings to it."""

    def test_parse_splits_city_and_state_when_both_are_given(self):
        # Act / Assert
        self.assertEqual(parse("Missoula, MT"), ("Missoula", "MT"))
        self.assertEqual(parse(" missoula ,  montana "), ("missoula", "MT"))
        self.assertEqual(parse("Boulder, CO 80302"), ("Boulder", "CO"))
        self.assertEqual(parse("New York, New York"), ("New York", "NY"))

    def test_parse_returns_only_one_part_when_only_one_is_given(self):
        # Act / Assert
        self.assertEqual(parse("Montana"), ("", "MT"))
        self.assertEqual(parse("MT"), ("", "MT"))
        self.assertEqual(parse("Missoula"), ("Missoula", ""))

    def test_parse_returns_empty_parts_when_location_is_empty(self):
        # Act / Assert
        for empty in ("", "   ", " , , "):
            self.assertEqual(parse(empty), ("", ""))

    def test_rank_is_city_when_posting_names_the_city(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.HIGH)

        # Act / Assert
        self.assertEqual(near.rank("Missoula, MT"), CITY)
        self.assertEqual(near.rank("MISSOULA, Montana, United States"), CITY)

    def test_rank_is_state_when_posting_is_elsewhere_in_the_state(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.HIGH)

        # Act / Assert
        self.assertEqual(near.rank("Helena, MT"), STATE)
        self.assertEqual(near.rank("Bozeman, Montana (Hybrid)"), STATE)
        self.assertEqual(near.rank("Denver, CO"), 0)

    def test_rank_is_zero_when_posting_has_no_location(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.HIGH)

        # Act / Assert
        self.assertEqual(near.rank(""), 0)
        self.assertEqual(near.rank(None), 0)

    def test_rank_ignores_state_name_when_it_is_inside_another_word(self):
        # Arrange
        near = Nearby("Wichita, KS", LocationWeight.HIGH)

        # Act
        rank = near.rank("Little Rock, Arkansas")

        # Assert
        self.assertEqual(rank, 0)

    def test_rank_ignores_lowercase_words_when_they_spell_an_abbreviation(self):
        # Arrange
        near = Nearby("Portland, OR", LocationWeight.HIGH)

        # Act / Assert
        self.assertEqual(near.rank("Remote in US or Canada"), 0)
        self.assertEqual(near.rank("Salem, OR"), STATE)
        self.assertEqual(near.rank("Salem, Oregon"), STATE)


class LocationReorderTests(SimpleTestCase):
    """R1, R2: how far nearby postings move in a list that is already in the chosen order."""

    def setUp(self):
        self.ids = list(range(40))
        self.not_near = {pk: 0 for pk in self.ids}

    def test_groups_city_then_state_then_rest_when_weight_is_high(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.HIGH)
        ranks = {1: 0, 2: STATE, 3: CITY, 4: 0, 5: CITY}

        # Act
        result = near.reorder([1, 2, 3, 4, 5], ranks)

        # Assert
        self.assertEqual(result, [3, 5, 2, 1, 4])

    def test_moves_city_job_up_ten_places_when_weight_is_low(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.LOW)

        # Act
        result = near.reorder(self.ids, self.not_near | {30: CITY})

        # Assert
        self.assertEqual(result.index(30), 20)

    def test_moves_state_job_up_five_places_when_weight_is_low(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.LOW)

        # Act
        result = near.reorder(self.ids, self.not_near | {30: STATE})

        # Assert
        self.assertEqual(result.index(30), 25)

    def test_moves_city_job_up_fifty_places_when_weight_is_medium(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.MEDIUM)
        ids = list(range(80))

        # Act
        result = near.reorder(ids, {pk: 0 for pk in ids} | {70: CITY})

        # Assert
        self.assertEqual(result.index(70), 20)

    def test_moves_job_to_the_top_when_it_is_fewer_places_down_than_the_weight(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.LOW)

        # Act
        result = near.reorder(self.ids, self.not_near | {3: CITY})

        # Assert
        self.assertEqual(result[0], 3)

    def test_moves_job_to_first_or_second_when_it_is_exactly_ten_or_eleven_places_down(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.LOW)

        # Act
        ten_down = near.reorder(self.ids, self.not_near | {10: CITY})
        eleven_down = near.reorder(self.ids, self.not_near | {11: CITY})

        # Assert
        self.assertEqual(ten_down.index(10), 0)
        self.assertEqual(eleven_down.index(11), 1)

    def test_keeps_every_job_once_when_several_move(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.LOW)
        ranks = self.not_near | {5: CITY, 12: STATE, 30: CITY, 39: STATE}

        # Act
        result = near.reorder(self.ids, ranks)

        # Assert
        self.assertEqual(sorted(result), self.ids)

    def test_returns_empty_list_when_there_are_no_results(self):
        # Act / Assert
        for weight in (LocationWeight.HIGH, LocationWeight.MEDIUM, LocationWeight.LOW):
            self.assertEqual(Nearby("Missoula, MT", weight).reorder([], {}), [])

    def test_adds_match_points_when_sorting_by_best_match(self):
        # Arrange
        medium = Nearby("Missoula, MT", LocationWeight.MEDIUM)
        low = Nearby("Missoula, MT", LocationWeight.LOW)
        high = Nearby("Missoula, MT", LocationWeight.HIGH)

        # Act / Assert
        self.assertEqual((medium.match_bonus(CITY), medium.match_bonus(STATE), medium.match_bonus(0)), (15, 7.5, 0))
        self.assertEqual((low.match_bonus(CITY), low.match_bonus(STATE)), (5, 2.5))
        self.assertEqual(high.match_bonus(CITY), 0)

    def test_leaves_order_alone_when_list_was_already_sorted_by_match_points(self):
        # Arrange
        near = Nearby("Missoula, MT", LocationWeight.LOW)

        # Act
        result = near.reorder(self.ids, self.not_near | {30: CITY}, by_match=True)

        # Assert
        self.assertEqual(result, self.ids)


class LocationForUserTests(SimpleTestCase):
    """R3: when a user's default location is used at all."""

    def user(self, location="Missoula, MT", weight=LocationWeight.HIGH):
        return get_user_model()(username="griz", default_location=location, location_weight=weight)

    def test_uses_location_when_user_has_one_and_weight_is_on(self):
        # Act
        near = Nearby.for_user(self.user())

        # Assert
        self.assertEqual((near.city, near.state, near.weight), ("Missoula", "MT", LocationWeight.HIGH))

    def test_is_off_when_weight_is_off(self):
        # Act / Assert
        self.assertIsNone(Nearby.for_user(self.user(weight=LocationWeight.OFF)))

    def test_is_off_when_location_is_empty_or_blank(self):
        # Act / Assert
        self.assertIsNone(Nearby.for_user(self.user(location="")))
        self.assertIsNone(Nearby.for_user(self.user(location="   ")))

    def test_is_off_when_visitor_is_logged_out(self):
        # Act / Assert
        self.assertIsNone(Nearby.for_user(AnonymousUser()))


@override_settings(JOB_FETCH=NO_FETCH)
class LocationSearchTests(TestCase):
    """R1, R2, R3, R5 through the search page."""

    NEWEST_FIRST = ["Denver Engineer", "Helena Engineer", "Missoula Engineer"]
    NEARBY_FIRST = ["Missoula Engineer", "Helena Engineer", "Denver Engineer"]

    def setUp(self):
        save_jobs([
            job(1, title="Denver Engineer", location="Denver, CO", date_posted=date(2026, 11, 20)),
            job(2, title="Helena Engineer", location="Helena, MT", date_posted=date(2026, 11, 10)),
            job(3, title="Missoula Engineer", location="Missoula, Montana, United States",
                date_posted=date(2026, 11, 1)),
        ])
        self.user = get_user_model().objects.create_user(
            "griz", password="pw-12345678", default_location="Missoula, MT")
        self.client.force_login(self.user)
        self.url = reverse("jobfinder:search_jobs")

    def titles(self, **params):
        """Every result's title in order, across all pages."""
        titles, page = [], 1
        while True:
            page_obj = self.client.get(self.url, {**params, "page": page}).context["page_obj"]
            titles += [j.title for j in page_obj]
            if not page_obj.has_next():
                return titles
            page += 1

    def set_weight(self, weight):
        self.user.location_weight = weight
        self.user.save()

    def add_denver_jobs(self, count):
        """Postings between Denver Engineer and Helena Engineer in newest-first order."""
        save_jobs([job(n, location="Denver, CO", date_posted=date(2026, 11, 15))
                   for n in range(10, 10 + count)])

    def test_lists_city_then_state_jobs_first_when_weight_is_high(self):
        # Arrange: "high" is the default for a new user.

        # Act
        result = self.titles()

        # Assert
        self.assertEqual(self.user.location_weight, LocationWeight.HIGH)
        self.assertEqual(result, self.NEARBY_FIRST)

    def test_keeps_location_first_when_searching_keywords(self):
        # Arrange
        save_jobs([job(4, title="Missoula Barista", location="Missoula, MT")])

        # Act
        result = self.titles(q="engineer")

        # Assert
        self.assertEqual(result, self.NEARBY_FIRST)

    def test_keeps_location_first_when_sorting_by_title(self):
        # Act
        result = self.titles(sort="title")

        # Assert
        self.assertEqual(result, self.NEARBY_FIRST)

    def test_moves_nearby_jobs_up_some_places_when_weight_is_low(self):
        # Arrange: newest first, Helena is 32nd and Missoula 33rd.
        self.add_denver_jobs(30)
        self.set_weight(LocationWeight.LOW)

        # Act
        result = self.titles()

        # Assert: Missoula up 10, Helena up 5 (and Missoula passed it).
        self.assertEqual(len(result), 33)
        self.assertEqual(result.index("Missoula Engineer"), 22)
        self.assertEqual(result.index("Helena Engineer"), 27)

    def test_moves_nearby_jobs_up_more_when_weight_is_medium(self):
        # Arrange: newest first, Helena is 62nd and Missoula 63rd.
        self.add_denver_jobs(60)
        self.set_weight(LocationWeight.MEDIUM)

        # Act
        result = self.titles()

        # Assert: Missoula up 50, Helena up 25 (and Missoula passed it).
        self.assertEqual(len(result), 63)
        self.assertEqual(result.index("Missoula Engineer"), 12)
        self.assertEqual(result.index("Helena Engineer"), 37)

    def test_uses_newest_first_order_when_weight_is_off(self):
        # Arrange
        self.set_weight(LocationWeight.OFF)

        # Act
        result = self.titles()

        # Assert
        self.assertEqual(result, self.NEWEST_FIRST)

    def test_uses_newest_first_order_when_location_is_empty(self):
        # Arrange
        self.user.default_location = ""
        self.user.save()

        # Act
        result = self.titles()
        page = self.client.get(self.url)

        # Assert
        self.assertEqual(result, self.NEWEST_FIRST)
        self.assertContains(page, "Set your location to see nearby jobs first.")

    def test_uses_newest_first_order_when_location_is_only_spaces(self):
        # Arrange
        self.user.default_location = "   "
        self.user.save()

        # Act
        result = self.titles()

        # Assert
        self.assertEqual(result, self.NEWEST_FIRST)

    def test_uses_newest_first_order_when_visitor_is_logged_out(self):
        # Arrange
        self.client.logout()

        # Act
        result = self.titles()
        page = self.client.get(self.url)

        # Assert
        self.assertEqual(result, self.NEWEST_FIRST)
        self.assertNotContains(page, "locationPanel")

    def test_searches_only_typed_place_when_search_box_has_a_location(self):
        # Act
        result = self.titles(location="Denver")
        page = self.client.get(self.url, {"location": "Denver"})

        # Assert
        self.assertEqual(result, ["Denver Engineer"])
        self.assertNotContains(page, "Near you")

    def test_shows_nearby_tags_when_jobs_are_in_the_city_or_state(self):
        # Act
        page = self.client.get(self.url)

        # Assert
        self.assertContains(page, "Near you", count=1)
        self.assertContains(page, "In Montana", count=1)
        self.assertContains(page, "jobs near Missoula, MT first")

    def test_shows_no_results_without_error_when_nothing_matches(self):
        # Arrange
        self.set_weight(LocationWeight.LOW)

        # Act
        page = self.client.get(self.url, {"q": "zookeeper"})

        # Assert
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["page_obj"].paginator.count, 0)


class LocationSettingsTests(TestCase):
    """R4: changing the default location from the profile and search pages."""

    def setUp(self):
        self.user = get_user_model().objects.create_user("griz", password="pw-12345678")
        self.client.force_login(self.user)
        self.url = reverse("jobfinder:update_search_location")
        self.profile = reverse("jobfinder:user_information") + "#search-location"

    def test_saves_tidied_location_and_weight_when_posted_from_search_page(self):
        # Arrange
        back = reverse("jobfinder:search_jobs") + "?q=engineer"

        # Act
        r = self.client.post(self.url, {"default_location": "  Bozeman,   MT ", "location_weight": "medium", "next": back})

        # Assert
        self.assertRedirects(r, back, fetch_redirect_response=False)
        self.user.refresh_from_db()
        self.assertEqual((self.user.default_location, self.user.location_weight), ("Bozeman, MT", "medium"))

    def test_returns_to_profile_when_no_next_page_is_given(self):
        # Act
        r = self.client.post(self.url, {"default_location": "Missoula, MT", "location_weight": "high"})

        # Assert
        self.assertRedirects(r, self.profile, fetch_redirect_response=False)

    def test_returns_to_profile_when_next_page_is_another_site(self):
        # Act
        r = self.client.post(self.url, {"default_location": "Missoula, MT", "next": "https://evil.example/"})

        # Assert
        self.assertRedirects(r, self.profile, fetch_redirect_response=False)

    def test_keeps_top_priority_when_weight_is_left_out(self):
        # Act
        self.client.post(self.url, {"default_location": "Missoula, MT"})

        # Assert
        self.user.refresh_from_db()
        self.assertEqual(self.user.location_weight, LocationWeight.HIGH)

    def test_clears_location_when_posted_empty(self):
        # Arrange
        self.user.default_location = "Missoula, MT"
        self.user.save()

        # Act
        r = self.client.post(self.url, {"default_location": "", "location_weight": "high"}, follow=True)

        # Assert
        self.user.refresh_from_db()
        self.assertEqual(self.user.default_location, "")
        self.assertContains(r, "Default location removed.")

    def test_keeps_old_values_when_weight_is_invalid(self):
        # Arrange
        self.user.default_location = "Helena, MT"
        self.user.save()

        # Act
        r = self.client.post(self.url, {"default_location": "Missoula, MT", "location_weight": "max"}, follow=True)

        # Assert
        self.user.refresh_from_db()
        self.assertEqual((self.user.default_location, self.user.location_weight), ("Helena, MT", "high"))
        self.assertContains(r, "Couldn&#x27;t save your location")

    def test_saves_location_when_it_is_exactly_100_characters(self):
        # Act
        self.client.post(self.url, {"default_location": "a" * 100, "location_weight": "low"})

        # Assert
        self.user.refresh_from_db()
        self.assertEqual(self.user.default_location, "a" * 100)

    def test_rejects_location_when_it_is_101_characters(self):
        # Act
        self.client.post(self.url, {"default_location": "a" * 101, "location_weight": "low"})

        # Assert
        self.user.refresh_from_db()
        self.assertEqual((self.user.default_location, self.user.location_weight), ("", "high"))

    def test_shows_saved_location_when_profile_page_opens(self):
        # Arrange
        self.user.default_location = "Missoula, MT"
        self.user.save()

        # Act
        page = self.client.get(reverse("jobfinder:user_information"))

        # Assert
        self.assertContains(page, 'value="Missoula, MT"')
        self.assertContains(page, "Job search location")

    def test_refuses_get_when_page_is_opened_directly(self):
        # Act
        r = self.client.get(self.url)

        # Assert
        self.assertEqual(r.status_code, 405)

    def test_requires_login_when_visitor_is_logged_out(self):
        # Arrange
        self.client.logout()

        # Act
        r = self.client.post(self.url, {"default_location": "Missoula, MT"})

        # Assert
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("login"), r["Location"])
