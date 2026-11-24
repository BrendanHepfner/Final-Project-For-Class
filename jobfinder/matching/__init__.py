"""Resume matching: score search results against the user's resume.

See JOB_DATA.md ("Resumes and match scores") and score.py for the formula.

    from jobfinder import matching
    fits = matching.score_results(posting_ids, resume, query="software intern")
    fits[posting_id]["score"]          # 0-100 pairing score
    fits[posting_id]["skills_missing"] # skills the posting asks for that the resume lacks
"""
import hashlib

from django.core.cache import cache

from .features import compute, fill_match_features  # noqa: F401
from .score import ROW_FIELDS, combine, local_scores, resume_skills  # noqa: F401

CACHE_SECONDS = 600
CHUNK = 900  # keeps each IN (...) under SQLite's variable limit


def load_rows(ids):
    """ROW_FIELDS for each posting id. Postings not indexed yet are indexed on the fly
    (not saved; the next refresh saves them)."""
    from ..models import JobPosting

    rows, missing = [], []
    for start in range(0, len(ids), CHUNK):
        for row in JobPosting.objects.filter(pk__in=ids[start:start + CHUNK]).values(*ROW_FIELDS):
            (missing if row["skills"] is None or row["match_terms"] is None else rows).append(row)
    if missing:
        text = {pk: (title, desc) for pk, title, desc in
                JobPosting.objects.filter(pk__in=[r["id"] for r in missing]).values_list("pk", "title", "description")}
        hashes = {}
        for row in missing:
            row["skills"], row["match_terms"] = compute(*text[row["id"]], hashes)
            rows.append(row)
    for row in rows:
        row["match_terms"] = bytes(row["match_terms"])
    return rows


def _cache_key(ids, resume, query, entry_level):
    sig = hashlib.md5(f"{','.join(map(str, ids))}|{query}|{entry_level}".encode()).hexdigest()
    return f"jobfinder:fits:{resume.pk}:{resume.updated_at.timestamp()}:{sig}"


def score_results(ids, resume, query="", entry_level=False):
    """Pairing scores for the postings `ids` (a search's results) against `resume`.

    Returns {posting id: dict with score, resume_score, keyword_score, salary_score,
    skills_matched, skills_missing, flags}. Cached for 10 minutes per (resume version,
    result set, query), so paging through results doesn't recompute it.
    """
    key = _cache_key(ids, resume, query, entry_level)
    local = cache.get(key)
    if local is None:
        local = local_scores(load_rows(ids), resume, query, entry_level)
        cache.set(key, local, CACHE_SECONDS)
    # combine() edits these dicts in place. That's safe: the cache stores a pickled copy.
    return combine(local, entry_level)
