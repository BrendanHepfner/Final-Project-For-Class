"""Resume matching: score search results against the user's resume.

See JOB_DATA.md ("Resumes and match scores") and score.py for the formula.

    from jobfinder import matching
    fits = matching.score_results(posting_ids, resume, query="software intern")
    fits[posting_id]["score"]          # 0-100 pairing score
    fits[posting_id]["skills_missing"] # skills the posting asks for that the resume lacks
"""
from .features import compute, fill_match_features  # noqa: F401
from .index import ROW_FIELDS, Columns, get_index
from .score import resume_skills, score_columns  # noqa: F401

# Most postings to index on the fly for one search (2 ms each). Only a first download has more;
# the rest go without a score until it finishes.
MAX_ON_THE_FLY = 300
CHUNK = 900  # keeps each IN (...) under SQLite's variable limit


def load_rows(ids):
    """ROW_FIELDS for each posting id. Postings with no match features yet get them on the
    fly (not saved; the next refresh saves them), but no more than MAX_ON_THE_FLY of them."""
    from ..models import JobPosting

    rows, missing = [], []
    for start in range(0, len(ids), CHUNK):
        for row in JobPosting.objects.filter(pk__in=ids[start:start + CHUNK]).values(*ROW_FIELDS):
            (missing if row["skills"] is None or row["match_terms"] is None else rows).append(row)
    place = {pk: i for i, pk in enumerate(ids)}  # the first results matter most
    missing = sorted(missing, key=lambda row: place[row["id"]])[:MAX_ON_THE_FLY]
    hashes = {}
    for start in range(0, len(missing), CHUNK):
        chunk = {row["id"]: row for row in missing[start:start + CHUNK]}
        for pk, title, description in JobPosting.objects.filter(pk__in=list(chunk)).values_list(
                "pk", "title", "description"):
            row = chunk[pk]
            row["skills"], row["match_terms"] = compute(title, description, hashes)
            rows.append(row)
    for row in rows:
        row["match_terms"] = bytes(row["match_terms"])
    return rows


def score_results(ids, resume, query="", entry_level=False):
    """Pairing scores for the postings `ids` (a search's results) against `resume`.

    Returns a mapping {posting id: dict with score, resume_score, keyword_score,
    salary_score, skills_matched, skills_missing, flags} (score.Fits). Each dict is made
    when it is looked up; to sort many postings use fits.score(id) instead.
    """
    import numpy as np

    index = get_index()
    wanted = np.array(ids, dtype=np.int64)
    at, known = index.locate(wanted)
    extra = load_rows(wanted[~known].tolist())
    cosines, extra_cosines = index.cosines(resume.match_terms, [r["match_terms"] for r in extra])
    columns = index.columns.take(at[known])
    cosines = cosines[at[known]]
    if extra:
        columns = columns.extend(Columns.from_rows(extra))
        cosines = np.concatenate([cosines, extra_cosines])
    return score_columns(columns, cosines, resume, query, entry_level)
