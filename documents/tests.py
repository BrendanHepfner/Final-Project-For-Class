"""Resume parsing, storage and the pairing score.

The scoring tests compare against a straight copy of the prototype's code
(the prototype's app/search.py `_score` + run_search, now in git history), so any change that makes the
numbers drift from the prototype fails here.
"""
import io
import random
import re
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from jobfinder import matching
from jobfinder.matching import score as score_mod
from jobfinder.matching.index import MatchIndex, get_index
from jobfinder.matching.text import SKILL_LIST, TfIdf, encode_terms, find_skills, phrase_in, stems
from jobfinder.models import JobPosting

from . import parsing, services
from .models import Resume

NO_FETCH = {"AUTO_REFRESH": False, "ENABLE_REMOTIVE": False, "GITHUB_LISTS": []}

RESUME_TEXT = """Jordan Rivera
jordan.rivera@example.com | (406) 555-0134 | Missoula, MT
linkedin.com/in/jordanrivera | github.com/jrivera

Summary
Computer science student who builds robotics and web software.

Education
University of Montana
Bachelor of Science in Computer Science, GPA: 3.7
May 2026

Experience
Software Engineering Intern Jun 2024 - Aug 2024
Acme Robotics
- Built ROS2 nodes in C++ and Python for sensor fusion
- Wrote Docker and GitHub Actions pipelines
Research Assistant Sep 2023 - May 2024
UM Autonomy Lab
- Trained PyTorch models for computer vision with OpenCV

Projects
Job Helper
Django and PostgreSQL web app with React front end.

Skills
Python, C++, ROS2, Docker, Django, SQL, Git, Linux
"""


# ---------------------------------------------------------------- prototype reference code

def proto_find_skills(text):
    low = " " + (text or "").lower() + " "
    return [sk for sk in SKILL_LIST
            if re.search(r"(?<![a-z0-9+#])" + re.escape(sk) + r"(?![a-z0-9+#])", low)]


def proto_title_match(title, phrases):
    t_low = (title or "").lower()
    t_stems = set(stems(title))
    best = 0.0
    for ph in phrases:
        for variant in [ph] + score_mod.TITLE_SYNONYMS.get(ph.lower(), []):
            if phrase_in(variant, t_stems, t_low) >= 1.0:
                verbatim = re.search(r"(?<![a-z0-9])" + re.escape(variant.lower()) + r"(?![a-z0-9])", t_low)
                best = max(best, 1.0 if verbatim else 0.85)
    return best


def proto_scores(jobs, profile, raw_text, query, entry_level=False):
    """The prototype's _score + score combination, verbatim except for data access."""
    phrases = [query] if query else []
    for j in jobs:
        j["_title"] = proto_title_match(j["title"], phrases)
        j["keyword_score"] = round(100 * j["_title"], 1)
    mids = sorted(((j.get("salary_min") or j["salary_max"]) + (j.get("salary_max") or j["salary_min"])) / 2
                  for j in jobs if j.get("salary_max") or j.get("salary_min"))
    for j in jobs:
        if j.get("salary_max") or j.get("salary_min"):
            mid = ((j.get("salary_min") or j["salary_max"]) + (j.get("salary_max") or j["salary_min"])) / 2
            rank = sum(1 for m in mids if m <= mid)
            j["salary_score"] = round(100 * rank / len(mids), 1)
        else:
            j["salary_score"] = 35.0
    rtext = parsing.profile_text(profile, raw_text)
    rskills = set(s.lower() for s in profile.get("skills", [])) | set(proto_find_skills(raw_text))
    for have, implies in score_mod.SKILL_IMPLIES.items():
        if have in rskills:
            rskills |= implies
    docs = [stems(f"{j['title']} {j.get('description') or ''}") for j in jobs]
    rdoc = stems(rtext)
    tf = TfIdf(docs + [rdoc])
    rvec = tf.vec(rdoc)
    cos = [tf.cosine(rvec, tf.vec(d)) for d in docs]
    maxc = max(cos) if cos else 1
    ryoe = float(profile.get("total_yoe") or 0)
    for j, c in zip(jobs, cos):
        jskills = set(proto_find_skills(f"{j['title']} {j.get('description') or ''}"))
        overlap = len(jskills & rskills) / len(jskills) if jskills else 0.3
        score = 60 * (c / maxc if maxc else 0) + 40 * overlap
        if j.get("min_yoe") is not None and j["min_yoe"] > ryoe + 1:
            score -= min(25, 5 * (j["min_yoe"] - ryoe))
        if not j.get("description") or len(j.get("description") or "") < 200:
            score = min(score, 45)
        j["resume_score"] = round(max(0, min(100, score)), 1)
        j["skills_matched"] = sorted(jskills & rskills)
        j["skills_missing"] = sorted(jskills - rskills)[:10]
    wr, wk, ws = 0.6, 0.3, 0.1
    for j in jobs:
        j["score"] = (wr * j["resume_score"] + wk * j["keyword_score"] + ws * j["salary_score"]) / (wr + wk + ws)
        if entry_level:  # "level unclear" comes from the prototype's _hard_filter
            unclear = j.get("level") == "mid" and j.get("min_yoe") is None
            j["score"] += 8 if j.get("level") in ("entry", "intern") else -5 if unclear else 0
        j["score"] = round(max(0, min(100, j["score"])), 1)
    return {j["id"]: j for j in jobs}


# ---------------------------------------------------------------- helpers

LOREM = ("design build test ship maintain software services robots sensors pipelines data models "
         "customers teams python c++ ros2 docker kubernetes sql react django pytorch opencv aws linux "
         "embedded systems firmware pcb design solidworks machine learning computer vision").split()


def posting(n, **extra):
    rng = random.Random(n)
    desc = " ".join(rng.choice(LOREM) for _ in range(rng.randint(30, 300)))
    fields = {"title": rng.choice(["Software Engineer Intern", "Robotics Intern", "Data Analyst",
                                   "Embedded Software Engineer", "Mechanical Engineer"]),
              "company": f"Co{n}", "location": "Denver, CO", "description": desc,
              "external_id": f"test:{n}", "source": "greenhouse",
              "salary_min": rng.choice([None, 60000, 80000, 120000]), "min_years_experience": rng.choice([None, 0, 3, 6]),
              "experience_level": rng.choice(["intern", "entry", "mid"])}
    fields["salary_max"] = fields["salary_min"] and fields["salary_min"] + 20000
    fields.update(extra)
    return JobPosting.objects.create(**fields)


class MediaTestCase(TestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media, JOB_FETCH=NO_FETCH)
        self.override.enable()
        self.user = get_user_model().objects.create_user("jordan", password="pw-12345-test")

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)

    def upload(self, text=RESUME_TEXT, name="resume.txt"):
        return services.create_resume(self.user, SimpleUploadedFile(name, text.encode()))


# ---------------------------------------------------------------- tests

class TextTests(TestCase):
    def test_fast_find_skills_matches_prototype(self):
        texts = [RESUME_TEXT, "C++ and C# with ROS2 (not ros), embedded c++, embedded C, node.js/next.js",
                 "machine learning, deep learning; control systems engineering; spring boot rest api",
                 "javascript typescript java go golang .net asp.net CI/CD GD&T power bi"]
        rng = random.Random(1)
        for _ in range(200):
            texts.append(" ".join(rng.choice(SKILL_LIST + LOREM + [",", "/", "-", "+"]) for _ in range(40)))
        for text in texts:
            self.assertEqual(find_skills(text), proto_find_skills(text), text)

    def test_vectorized_tfidf_matches_prototype(self):
        rng = random.Random(7)
        words = [f"w{i}" for i in range(60)]
        docs = [[rng.choice(words) for _ in range(rng.randint(0, 80))] for _ in range(40)]
        rdoc = [rng.choice(words + ["only-in-resume"]) for _ in range(50)]
        tf = TfIdf(docs + [rdoc])
        rvec = tf.vec(rdoc)
        expected = [tf.cosine(rvec, tf.vec(d)) for d in docs]
        JobPosting.objects.bulk_create(
            JobPosting(title=f"t{i}", company="c", apply_url="https://x.com", external_id=f"t:{i}", skills=[],
                       match_terms=encode_terms(d, 500)) for i, d in enumerate(docs))
        got, extra = MatchIndex.build().cosines(encode_terms(rdoc, 500), [encode_terms(d, 500) for d in docs])
        self.assertEqual(len(got), len(expected))
        for e, g in zip(expected, extra):
            self.assertAlmostEqual(e, g, places=10)
        for e, g in zip(expected, got):
            self.assertAlmostEqual(e, g, places=10)


class ParsingTests(MediaTestCase):
    def test_heuristic_parse(self):
        p = parsing.heuristic_parse(RESUME_TEXT)
        self.assertEqual(p["name"], "Jordan Rivera")
        self.assertEqual(p["email"], "jordan.rivera@example.com")
        self.assertIn("ros2", p["skills"])
        self.assertEqual(len(p["experience"]), 2)
        self.assertEqual(p["experience"][0]["company"], "Acme Robotics")
        self.assertEqual(p["total_yoe"], 0.8)  # Jun-Aug (2 months) + Sep-May (8 months)

    def test_docx_upload_view(self):
        import docx

        d = docx.Document()
        for line in RESUME_TEXT.splitlines():
            d.add_paragraph(line)
        buf = io.BytesIO()
        d.save(buf)
        self.client.force_login(self.user)
        response = self.client.post(reverse("documents:resume_upload"), {
            "document": SimpleUploadedFile("Jordan.docx", buf.getvalue()), "name": "",
        })
        resume = Resume.objects.get()
        self.assertRedirects(response, resume.get_absolute_url())
        self.assertTrue(resume.is_primary)
        self.assertEqual(resume.name, "Jordan")
        self.assertEqual(resume.degree, "bachelor")
        self.assertIn("docker", resume.skills)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Jordan")  # empty profile fields filled in
        self.assertEqual(self.user.school, "University of Montana")
        self.assertIn("Acme Robotics", self.user.resume_text)

    def test_rejects_bad_files(self):
        with self.assertRaises(services.ResumeError):
            services.create_resume(self.user, SimpleUploadedFile("photo.png", b"x"))
        with self.assertRaises(services.ResumeError):
            services.create_resume(self.user, SimpleUploadedFile("blank.txt", b"   "))

    def test_edit_rebuilds_match_fields(self):
        resume = self.upload()
        self.client.force_login(self.user)
        self.client.post(resume.get_absolute_url(), {
            "name": "Mine", "skills": "Rust, Go, rust", "total_yoe": "4", "summary": "x"})
        resume.refresh_from_db()
        self.assertEqual(resume.profile["skills"], ["Rust", "Go"])
        self.assertEqual(resume.total_yoe, 4)
        self.assertIn("rust", resume.skills)
        self.assertTrue(resume.edited)

    def test_file_is_private(self):
        resume = self.upload()
        other = get_user_model().objects.create_user("other", password="pw-12345-test")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("documents:resume_file", args=[resume.pk])).status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("documents:resume_file", args=[resume.pk])).status_code, 200)

    def test_delete_moves_primary(self):
        first = self.upload()
        second = self.upload(name="second.txt")
        self.assertFalse(second.is_primary)
        services.delete_resume(first)
        second.refresh_from_db()
        self.assertTrue(second.is_primary)


class PairingScoreTests(MediaTestCase):
    def test_scores_match_prototype(self):
        resume = self.upload()
        jobs = [posting(n) for n in range(40)] + [posting(99, description="")]  # one with no description
        matching.fill_match_features()
        for query, entry in (("software intern", False), ("robotics intern", True), ("", False)):
            fits = matching.score_results([j.pk for j in jobs], resume, query, entry_level=entry)
            ref = proto_scores([{"id": j.pk, "title": j.title, "description": j.description,
                                 "salary_min": j.salary_min, "salary_max": j.salary_max,
                                 "min_yoe": j.min_years_experience, "level": j.experience_level} for j in jobs],
                               resume.profile, resume.raw_text, query, entry)
            for pk, fit in fits.items():
                r = ref[pk]
                self.assertEqual(fit["resume_score"], r["resume_score"])
                self.assertEqual(fit["salary_score"], r["salary_score"])
                self.assertEqual(fit["skills_matched"], r["skills_matched"])
                self.assertEqual(fit["skills_missing"], r["skills_missing"])
                if query:  # with no keywords the keyword weight is dropped (the prototype requires keywords)
                    self.assertEqual(fit["keyword_score"], r["keyword_score"])
                    self.assertEqual(fit["score"], r["score"],
                                     (query, entry, fit["resume_score"], fit["keyword_score"], fit["salary_score"],
                                      fit["level"], fit["flags"], r.get("level"), r.get("min_yoe")))

    def test_unindexed_postings_are_scored_too(self):
        resume = self.upload()
        a, b = posting(1), posting(2)
        matching.fill_match_features(JobPosting.objects.filter(pk=a.pk))
        fits = matching.score_results([a.pk, b.pk], resume, "engineer")
        self.assertEqual(set(fits), {a.pk, b.pk})

    def test_text_change_resets_features(self):
        from jobfinder.scraper.store import save_jobs

        job = {"external_id": "gh:x:1", "source": "greenhouse", "company": "X", "title": "Engineer",
               "apply_url": "https://x.com/1", "description": "python"}
        save_jobs([job])
        matching.fill_match_features()
        self.assertEqual(JobPosting.objects.get().skills, ["python"])
        save_jobs([{**job, "description": "rust and docker"}])
        self.assertIsNone(JobPosting.objects.get().skills)
        matching.fill_match_features()
        self.assertEqual(JobPosting.objects.get().skills, ["docker", "rust"])

    def test_index_follows_changes(self):
        resume = self.upload()
        job = posting(1, salary_min=None, salary_max=None)
        matching.fill_match_features()
        self.assertFalse(matching.score_results([job.pk], resume)[job.pk]["has_pay"])
        first = get_index()
        self.assertIs(get_index(), first)  # nothing changed, so nothing is rebuilt
        job.salary_min = 90000
        job.save()  # as admin does
        self.assertTrue(matching.score_results([job.pk], resume)[job.pk]["has_pay"])

    def test_posting_missing_from_the_index_scores_the_same(self):
        """A posting saved after the index was built is scored from its row."""
        resume = self.upload()
        jobs = [posting(n) for n in range(20)]
        matching.fill_match_features()
        ids = [j.pk for j in jobs]
        before = dict(matching.score_results(ids, resume, "software intern"))
        new = posting(50)
        matching.fill_match_features()
        index = get_index()
        JobPosting.objects.filter(pk=new.pk).update(is_active=False)
        matching.index.mark_changed()
        matching.index.refresh_index()  # without `new`
        self.assertFalse(get_index().locate([new.pk])[1][0])
        fits = matching.score_results([*ids, new.pk], resume, "software intern")
        self.assertEqual(set(fits), {*ids, new.pk})
        cos_in, _ = index.cosines(resume.match_terms)
        new.refresh_from_db()
        _, cos_out = get_index().cosines(resume.match_terms, [bytes(new.match_terms)])
        # Word rarity is measured without it, so the numbers are close but not equal.
        self.assertAlmostEqual(cos_in[index.locate([new.pk])[0][0]], cos_out[0], delta=0.05)
        # An indexed posting scored as if it were missing gets exactly the same similarity.
        current = get_index()
        job = JobPosting.objects.get(pk=ids[3])
        cos_in, cos_out = current.cosines(resume.match_terms, [bytes(job.match_terms)])
        self.assertAlmostEqual(cos_in[current.locate([job.pk])[0][0]], cos_out[0], places=12)
        self.assertEqual(set(before), set(ids))

    def test_index_file_round_trip(self):
        import numpy as np

        resume = self.upload()
        jobs = [posting(n, clearance="Secret clearance") for n in range(10)]
        matching.fill_match_features()
        index = get_index()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "match_index.npz"
            self.assertIsNone(MatchIndex.load(path))
            index.save(path)
            loaded = MatchIndex.load(path)
            path.write_bytes(path.read_bytes()[:500])
            with self.assertLogs("jobfinder.matching", "WARNING"):
                self.assertIsNone(MatchIndex.load(path))
        self.assertEqual((loaded.database, loaded.token), (index.database, index.token))
        self.assertEqual(loaded.columns.clearances.tolist(), ["Secret clearance"] * len(jobs))
        np.testing.assert_array_equal(loaded.cosines(resume.match_terms)[0], index.cosines(resume.match_terms)[0])

    def test_no_postings(self):
        self.assertEqual(dict(matching.score_results([], self.upload(), "intern")), {})

    def test_search_page_sorts_by_match(self):
        self.upload()
        for n in range(30):
            posting(n)
        self.client.force_login(self.user)
        response = self.client.get(reverse("jobfinder:search_jobs"), {"q": "intern"})
        jobs = list(response.context["page_obj"])
        scores = [j.fit["score"] for j in jobs]
        self.assertTrue(jobs and all(j.fit for j in jobs))
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertContains(response, "match-score")
        # Another sort still shows the scores.
        response = self.client.get(reverse("jobfinder:search_jobs"), {"q": "intern", "sort": "title"})
        titles = [j.title for j in response.context["page_obj"]]
        self.assertEqual(titles, sorted(titles))

    def test_search_without_resume_has_no_scores(self):
        posting(1)
        self.client.force_login(self.user)
        response = self.client.get(reverse("jobfinder:search_jobs"))
        self.assertIsNone(response.context["page_obj"][0].fit)
        self.assertContains(response, "Upload your resume")

    def test_match_against_none_shows_the_plain_view(self):
        """Picking "None" turns off scores and sorts by newest, like having no resume."""
        self.upload()
        for n in range(5):
            posting(n)
        self.client.force_login(self.user)
        response = self.client.get(reverse("jobfinder:search_jobs"), {"resume": "none"})
        self.assertIsNone(response.context["resume"])
        self.assertTrue(all(j.fit is None for j in response.context["page_obj"]))
        self.assertNotContains(response, "match-score")
        self.assertNotContains(response, "Upload your resume")  # they have one, they just chose None
        self.assertContains(response, '<option value="none" selected>None</option>', html=True)
        # Counts as an active filter, so the panel opens and shows why there are no scores.
        self.assertEqual(response.context["form"].filter_count, 1)
        # "Best match" with None falls back to newest instead of erroring.
        response = self.client.get(reverse("jobfinder:search_jobs"), {"resume": "none", "sort": "match"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["form"].filter_count, 1)

    def test_match_sort_script_only_for_resume_users(self):
        """match-sort.js (hides "Best match" while matching against None) needs both dropdowns."""
        self.client.force_login(self.user)
        url = reverse("jobfinder:search_jobs")
        self.assertNotContains(self.client.get(url), "match-sort.js")
        self.upload()
        response = self.client.get(url, {"resume": "none"})  # still loaded with None picked
        self.assertContains(response, "match-sort.js")
        self.assertContains(response, 'id="id_resume"')
        self.assertContains(response, 'id="id_sort"')

    def test_detail_page_comparison(self):
        self.upload()
        job = posting(1, description="We need python, rust and kubernetes. " * 10, min_years_experience=5)
        self.client.force_login(self.user)
        response = self.client.get(job.get_absolute_url())
        comparison = response.context["comparison"]
        self.assertIn("python", comparison["matched"])
        self.assertIn("docker", matching.resume_skills(comparison["resume"]))  # kubernetes implies docker
        self.assertIn("rust", comparison["missing"])
        self.assertTrue(comparison["years_short"])


class SkillChipTests(MediaTestCase):
    """Clicking a skill under a posting adds it to / removes it from the resume."""

    def setUp(self):
        super().setUp()
        self.resume = self.upload()
        self.url = reverse("documents:resume_skill", args=[self.resume.pk])
        self.client.force_login(self.user)

    def click(self, skill, action, **extra):
        return self.client.post(self.url, {"skill": skill, "action": action, **extra},
                                HTTP_ACCEPT="application/json")

    def test_remove_skill_the_resume_text_mentions(self):
        self.assertIn("python", matching.resume_skills(self.resume))
        data = self.click("python", "remove").json()
        self.assertEqual((data["skill"], data["have"]), ("python", False))
        self.assertNotIn("python", data["skills"])
        self.resume.refresh_from_db()
        # Gone even though "Python" is still in the resume text.
        self.assertNotIn("python", self.resume.skills)
        self.assertNotIn("Python", self.resume.profile["skills"])
        self.assertEqual(self.resume.profile["skills_removed"], ["python"])
        self.assertTrue(self.resume.edited)
        job = posting(1, description="We use python and docker every day. " * 10)
        fits = matching.score_results([job.pk], self.resume, "intern")
        self.assertIn("python", fits[job.pk]["skills_missing"])
        self.assertIn("docker", fits[job.pk]["skills_matched"])

    def test_remove_implied_skill(self):
        # PyTorch implies machine learning; removing it sticks anyway.
        self.assertIn("machine learning", matching.resume_skills(self.resume))
        self.click("machine learning", "remove")
        self.resume.refresh_from_db()
        self.assertNotIn("machine learning", matching.resume_skills(self.resume))
        self.assertIn("pytorch", matching.resume_skills(self.resume))

    def test_add_and_undo(self):
        data = self.click(" Rust ", "add").json()
        self.assertEqual((data["skill"], data["have"]), ("rust", True))
        self.resume.refresh_from_db()
        self.assertIn("rust", self.resume.skills)
        self.assertIn("rust", self.resume.profile["skills"])
        self.click("python", "remove")
        self.click("python", "add")  # clicking again undoes it
        self.resume.refresh_from_db()
        self.assertIn("python", self.resume.skills)
        self.assertEqual(self.resume.profile["skills_removed"], [])

    def test_scores_change_after_a_click(self):
        job = posting(1, description="Rust and kubernetes services. " * 10)
        before = matching.score_results([job.pk], self.resume, "")[job.pk]
        self.click("rust", "add")
        self.resume.refresh_from_db()  # new updated_at, so the cached scores aren't reused
        after = matching.score_results([job.pk], self.resume, "")[job.pk]
        self.assertIn("rust", after["skills_matched"])
        self.assertGreater(after["resume_score"], before["resume_score"])

    def test_typing_a_removed_skill_back_undoes_it(self):
        self.click("python", "remove")
        self.resume.refresh_from_db()
        self.client.post(self.resume.get_absolute_url(), {
            "name": "Mine", "skills": "Python, C++", "total_yoe": "1", "summary": ""})
        self.resume.refresh_from_db()
        self.assertEqual(self.resume.profile["skills_removed"], [])
        self.assertIn("python", self.resume.skills)

    def test_reparse_clears_removed_skills(self):
        self.click("python", "remove")
        self.resume.refresh_from_db()
        services.reparse(self.resume)
        self.assertIn("python", self.resume.skills)

    def test_bad_requests(self):
        self.assertEqual(self.click("python", "toggle").status_code, 400)
        self.assertEqual(self.click("   ", "add").status_code, 400)
        other = get_user_model().objects.create_user("someone", password="pw-12345-test")
        self.client.force_login(other)
        self.assertEqual(self.click("python", "remove").status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)  # login required

    def test_plain_form_post_redirects(self):
        r = self.client.post(self.url, {"skill": "rust", "action": "add", "next": "/search/?q=intern"})
        self.assertRedirects(r, "/search/?q=intern", fetch_redirect_response=False)
        r = self.client.post(self.url, {"skill": "go", "action": "add", "next": "https://evil.example/"})
        self.assertRedirects(r, self.resume.get_absolute_url())
        page = self.client.get(self.resume.get_absolute_url())
        self.assertContains(page, 'value="rust"')

    def test_resume_page_lists_removed_skills(self):
        self.click("python", "remove")
        page = self.client.get(self.resume.get_absolute_url())
        self.assertContains(page, "Skills you removed")

    def test_chips_on_search_and_job_pages(self):
        job = posting(1, description="We need python, rust and kubernetes. " * 10)
        r = self.client.get(reverse("jobfinder:search_jobs"))
        self.assertContains(r, f'data-skill-url="{self.url}"')
        self.assertContains(r, 'skill-chip have text-bg-success-subtle text-success-emphasis border-success-subtle me-1" data-skill="python"')
        self.assertContains(r, 'skill-chip missing text-bg-danger-subtle text-danger-emphasis border-danger-subtle me-1" data-skill="rust"')
        self.assertContains(r, "js/skill-chips.js")
        r = self.client.get(job.get_absolute_url())
        self.assertContains(r, f'data-skill-url="{self.url}"')
        self.assertContains(r, 'data-skill="rust"')


# ---------------------------------------------------------------- semantic matching

class FakeModel:
    """Stands in for the semantic model (no download in tests). Words about the same thing
    share a dimension, so "teach kids" is close to "Elementary School Teacher"."""

    CONCEPTS = {"teach": 0, "teacher": 0, "teaching": 0, "kids": 1, "children": 1, "elementary": 1,
                "school": 1, "software": 2, "python": 2, "engineer": 2, "developer": 2, "django": 2,
                "nurse": 3, "patient": 3, "clinical": 3, "icu": 3}

    def encode(self, texts):
        import numpy as np

        vectors = np.zeros((len(texts), 24), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in re.findall(r"[a-z]+", text.lower()):
                vectors[row, self.CONCEPTS.get(word, 8 + sum(map(ord, word)) % 16)] += 1
        return vectors


class SemanticMatchingTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch("jobfinder.matching.semantic.get_model", return_value=FakeModel())
        patcher.start()
        self.addCleanup(patcher.stop)

    def job(self, n, title, description, **extra):
        return posting(n, title=title, description=description * 4, salary_min=None, salary_max=None,
                       min_years_experience=None, **extra)

    def test_resume_fit_uses_meaning(self):
        resume = self.upload("Software developer. Python and Django. " * 5)
        coder = self.job(1, "Software Engineer", "Build web apps in Python with Django. ")
        nurse = self.job(2, "ICU Nurse", "Clinical patient care on the ICU floor. ")
        matching.fill_match_features()
        index = get_index()
        self.assertEqual(index.vector_model, "minishlab/potion-base-8M")
        self.assertEqual(index.vectors.shape[0], 2)
        fits = matching.score_results([coder.pk, nurse.pk], resume)
        self.assertGreater(fits[coder.pk]["resume_score"], fits[nurse.pk]["resume_score"])

    def test_vectors_are_added_once_the_model_is_there(self):
        resume = self.upload()
        jobs = [posting(n) for n in range(5)]
        matching.fill_match_features()
        with mock.patch("jobfinder.matching.semantic.get_model", return_value=None):
            self.assertIsNone(get_index().vectors)  # built without the model
            self.assertEqual(set(matching.score_results([j.pk for j in jobs], resume)), {j.pk for j in jobs})
        index = get_index()  # the model is back: rebuilt with vectors
        self.assertEqual(index.vectors.shape[0], 5)
        self.assertIs(get_index(), index)

    def test_index_file_keeps_vectors(self):
        import numpy as np

        for n in range(4):
            posting(n)
        matching.fill_match_features()
        index = get_index()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "match_index.npz"
            index.save(path)
            loaded = MatchIndex.load(path)
        self.assertEqual(loaded.vector_model, index.vector_model)
        self.assertEqual(loaded.vectors.dtype, np.float32)
        np.testing.assert_allclose(loaded.vectors, index.vectors, atol=1e-3)

    def test_unindexed_postings_get_vectors_on_the_fly(self):
        resume = self.upload("Software developer. Python and Django. " * 5)
        nurse = self.job(1, "ICU Nurse", "Clinical patient care on the ICU floor. ")
        matching.fill_match_features()
        get_index()
        coder = self.job(2, "Software Engineer", "Build web apps in Python with Django. ")
        matching.fill_match_features()
        with mock.patch("jobfinder.matching.index._refresh_in_background"):  # keep the old index
            matching.index.REBUILD_NOW_LIMIT, limit = 0, matching.index.REBUILD_NOW_LIMIT
            try:
                self.assertFalse(get_index().locate([coder.pk])[1][0])
                fits = matching.score_results([coder.pk, nurse.pk], resume)
            finally:
                matching.index.REBUILD_NOW_LIMIT = limit
        self.assertGreater(fits[coder.pk]["resume_score"], fits[nurse.pk]["resume_score"])

    def test_search_lists_related_postings_when_few_match(self):
        teacher = self.job(1, "Elementary School Teacher", "Help children learn to read. ")
        self.job(2, "Software Engineer", "Build web apps in Python with Django. ")
        far = self.job(3, "Kindergarten Teacher", "Teaching children every day. ", location="Boise, ID")
        matching.fill_match_features()
        url = reverse("jobfinder:search_jobs")
        response = self.client.get(url, {"q": "teach kids"})
        self.assertEqual(response.context["page_obj"].paginator.count, 0)  # no posting says "kids"
        self.assertCountEqual([j.pk for j in response.context["related_jobs"]], [teacher.pk, far.pk])
        self.assertContains(response, "Related postings")
        self.assertContains(response, "No postings contain all of those words.")
        # Related postings pass the same filters.
        response = self.client.get(url, {"q": "teach kids", "location": "Denver"})
        self.assertEqual([j.pk for j in response.context["related_jobs"]], [teacher.pk])
        # With a resume they are scored too.
        self.upload()
        self.client.force_login(self.user)
        response = self.client.get(url, {"q": "teach kids"})
        self.assertTrue(all(j.fit for j in response.context["related_jobs"]))
        # Nothing similar: nothing related.
        self.assertEqual(self.client.get(url, {"q": "zzqqxx"}).context["related_jobs"], [])

    def test_no_related_postings_when_enough_match(self):
        for n in range(12):
            self.job(n, "Teacher", "Teach children. ")
        matching.fill_match_features()
        response = self.client.get(reverse("jobfinder:search_jobs"), {"q": "teacher"})
        self.assertEqual(response.context["related_jobs"], [])
        self.assertNotContains(response, "Related postings")


class SemanticSetupTests(TestCase):
    """The model itself: loading it, turning it off, downloading it (no network)."""

    def test_off_switch(self):
        from jobfinder.matching import semantic

        with override_settings(JOB_FETCH={**NO_FETCH, "SEMANTIC_MATCHING": False}):
            self.assertIsNone(semantic.wanted_model())
            self.assertIsNone(semantic.get_model())
            self.assertFalse(semantic.download_model())

    def test_tests_never_use_a_real_model(self):
        from jobfinder.matching import semantic

        with override_settings(JOB_FETCH=NO_FETCH):
            self.assertIsNone(semantic.model_dir("any/model"))  # in-memory database
            self.assertIsNone(semantic.get_model())

    def test_download_is_all_or_nothing(self):
        from jobfinder.matching import semantic

        def fake_download(name, local_dir, allow_patterns):
            Path(local_dir).mkdir(parents=True)
            for file in allow_patterns:
                (Path(local_dir) / file).write_text("{}")

        with tempfile.TemporaryDirectory() as folder, override_settings(JOB_FETCH=NO_FETCH), \
                mock.patch.object(semantic, "model_dir", return_value=Path(folder) / "models" / "m"):
            with mock.patch("huggingface_hub.snapshot_download", side_effect=OSError("offline")):
                self.assertFalse(semantic.download_model())
            self.assertFalse((Path(folder) / "models").exists() and any((Path(folder) / "models").iterdir()))  # nothing half-done
            with mock.patch("huggingface_hub.snapshot_download", side_effect=fake_download):
                self.assertTrue(semantic.download_model())
            self.assertEqual(sorted(p.name for p in (Path(folder) / "models").iterdir()), ["m"])
            self.assertTrue(semantic.download_model())  # already there: nothing to do
