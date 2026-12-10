"""Resume matching: score search results against the user's resume.

See JOB_DATA.md ("Resumes and match scores") and score.py for the formula.

    from jobfinder import matching
    fits = matching.score_results(posting_ids, resume, query="software intern")
    fits[posting_id]["score"]          # 0-100 pairing score
    fits[posting_id]["skills_missing"] # skills the posting asks for that the resume lacks

    matching.related("teach kids", candidate_ids)   # postings about the same thing (semantic.py)
"""
from . import semantic  # noqa: F401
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


# Least similarity (cosine, -1 to 1) for a posting to count as related to a search.
RELATED_MIN_SIMILARITY = 0.5
RELATED_POOL = 500  # most postings checked against the page's filters
# A posting no closer to the resume than this percentile of all open postings gets no
# resume-similarity points (see _semantic_fit).
TYPICAL_PERCENTILE = 90


def _semantic_model(index):
    """The semantic model, when the index has vectors from it; else None (TF-IDF is used)."""
    from . import semantic

    model = semantic.get_model()
    if model is None or index.vectors is None or index.vector_model != semantic.wanted_model():
        return None
    return model


def _semantic_fit(index, model, resume, rows, extra):
    """How close each posting is in meaning to the resume (the indexed ones at `rows`, then
    `extra`), measured from a typical posting: one no closer than TYPICAL_PERCENTILE of them gets 0."""
    import numpy as np
    from django.db.models.functions import Substr

    from ..models import JobPosting
    from . import semantic

    vector = semantic.resume_vector(model, resume)
    everywhere = index.vectors @ vector
    typical = float(np.percentile(everywhere, TYPICAL_PERCENTILE)) if len(everywhere) else 0.0
    similarity = everywhere[rows]
    if extra:
        heads = {}
        pks = [row["id"] for row in extra]
        for start in range(0, len(pks), CHUNK):
            heads.update(JobPosting.objects.filter(pk__in=pks[start:start + CHUNK])
                         .annotate(head=Substr("description", 1, semantic.TEXT_CHARS)).values_list("pk", "head"))
        texts = [semantic.posting_text(row["title"], heads.get(row["id"])) for row in extra]
        similarity = np.concatenate([similarity, semantic.encode(model, texts) @ vector])
    return np.clip(similarity - typical, 0, None)


def related(query, postings, exclude=(), limit=10):
    """Ids of postings in the queryset `postings` closest in meaning to `query`, closest first,
    leaving out `exclude` and anything less similar than RELATED_MIN_SIMILARITY. [] without
    the semantic model. For keyword searches that find few postings.

    Ranks every indexed posting first (about a millisecond), then asks the database which of
    the closest RELATED_POOL also pass the page's filters, instead of reading every id."""
    import numpy as np

    from . import semantic

    index = get_index()
    model = _semantic_model(index)
    if model is None:
        return []
    vector = semantic.encode(model, [query])[0]
    similarity = index.vectors @ vector  # all zeros when the query has no words the model knows
    close = np.flatnonzero(similarity >= RELATED_MIN_SIMILARITY)
    close = close[np.argsort(-similarity[close], kind="stable")][:RELATED_POOL]
    if not len(close):
        return []
    skip = set(exclude)
    pool = [pk for pk in index.columns.ids[close].tolist() if pk not in skip]
    allowed = set()
    for start in range(0, len(pool), CHUNK):
        allowed.update(postings.filter(pk__in=pool[start:start + CHUNK]).values_list("pk", flat=True))
    return [pk for pk in pool if pk in allowed][:limit]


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
    columns = index.columns.take(at[known])
    model = _semantic_model(index)
    if model is not None:
        similarity = _semantic_fit(index, model, resume, at[known], extra)
    else:  # the prototype's TF-IDF
        cosines, extra_cosines = index.cosines(resume.match_terms, [r["match_terms"] for r in extra])
        similarity = np.concatenate([cosines[at[known]], extra_cosines])
    if extra:
        columns = columns.extend(Columns.from_rows(extra))
    return score_columns(columns, similarity, resume, query, entry_level)
