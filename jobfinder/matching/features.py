"""Per-posting match features, stored on JobPosting so search can score quickly:

    JobPosting.skills       vocabulary skills in the title + description (JSON list)
    JobPosting.match_terms  stem counts of the title + description (text.encode_terms)

Both are None until computed. They're reset whenever a refresh changes a posting's text
(see scraper/store.py) and filled in by fill_match_features(), which every refresh runs.
"""
import logging

from django.db import transaction

from ..models import JobPosting
from .index import mark_changed
from .text import encode_terms, find_skills, stems

log = logging.getLogger("jobfinder.matching")

CHUNK = 500


def posting_text(title, description):
    # The prototype scores "title description" as one document.
    return f"{title} {description or ''}"


def compute(title, description, cache=None):
    """(skills, match_terms) for one posting."""
    text = posting_text(title, description)
    return find_skills(text), encode_terms(stems(text), len(description or ""), cache)


def fill_match_features(queryset=None, report=None):
    """Compute skills/match_terms for open postings that don't have them yet.

    About 2 ms per posting, so the first run on a full database takes a minute or two;
    after that only new or changed postings need it. Returns how many were filled.
    """
    report = report or (lambda msg: None)
    qs = queryset if queryset is not None else JobPosting.objects.filter(is_active=True)
    qs = qs.filter(skills__isnull=True)
    pks = list(qs.values_list("pk", flat=True))
    if not pks:
        return 0
    if len(pks) > 1000:
        report(f"  Indexing {len(pks)} postings for resume matching...")
    cache = {}
    for start in range(0, len(pks), CHUNK):
        batch = []
        rows = JobPosting.objects.filter(pk__in=pks[start:start + CHUNK]).values_list(
            "pk", "title", "description")
        for pk, title, description in rows:
            skills, terms = compute(title, description, cache)
            batch.append(JobPosting(pk=pk, skills=skills, match_terms=terms))
        with transaction.atomic():
            JobPosting.objects.bulk_update(batch, ["skills", "match_terms"], batch_size=250)
        if len(cache) > 500_000:
            cache.clear()
    mark_changed()
    return len(pks)
