"""The pairing score: how well each search result fits the user's resume.

Same formula as the prototype (app/search.py, _score and run_search), 0-100:

    score = 0.6 * resume_score + 0.3 * keyword_score + 0.1 * salary_score
            (+8 for intern/entry postings, -5 for "level unclear", when searching entry-level only)

    resume_score  = 60 * cosine / best cosine in the results   (TF-IDF, resume vs. posting text)
                  + 40 * share of the posting's skills the resume has
                  - up to 25 when the posting wants more years than the resume shows (+1 grace)
                  capped at 45 when the posting has (almost) no description
    keyword_score = 100 * how well the title matches the search keywords
    salary_score  = pay percentile among results that list pay (35 if not listed)

The weights are settings (JOB_FETCH, see conf.py).

Unlike the prototype, the whole result set is scored at once using the stored term
index (features.py), with numpy doing the TF-IDF math. The numbers are the same.
"""
import bisect
import re

from ..scraper.conf import setting
from .text import decode_terms, phrase_in, split_phrases, stems, text_length

TITLE_SYNONYMS = {
    "intern": ["internship", "co-op", "coop"],
    "internship": ["intern", "co-op"],
    "swe": ["software engineer", "software developer"],
    "sde": ["software development engineer", "software engineer"],
    "software engineer": ["software developer", "software development engineer"],
    "ml engineer": ["machine learning engineer"],
    "machine learning engineer": ["ml engineer"],
    "sales development representative": ["sdr", "business development representative", "bdr"],
    "sdr": ["sales development representative", "business development representative", "bdr"],
    "account executive": ["ae"],
    "new grad": ["new graduate", "university graduate", "early career", "entry level"],
}

SKILL_IMPLIES = {
    "ros2": {"ros", "robotics"}, "pytorch": {"machine learning", "deep learning"},
    "tensorflow": {"machine learning", "deep learning"}, "opencv": {"computer vision"},
    "slam": {"localization", "perception"}, "golang": {"go"}, "postgresql": {"sql"}, "mysql": {"sql"},
    "kubernetes": {"docker"}, "next.js": {"react", "javascript"}, "typescript": {"javascript"},
}

# What search needs from each result row (JobPosting values()).
ROW_FIELDS = ("id", "title", "salary_min", "salary_max", "min_years_experience",
              "experience_level", "clearance", "skills", "match_terms")


def title_match(title, phrases):
    t_low = (title or "").lower()
    t_stems = set(stems(title))
    best = 0.0
    for ph in phrases:
        for variant in [ph] + TITLE_SYNONYMS.get(ph.lower(), []):
            s = phrase_in(variant, t_stems, t_low)
            # Require every word of the phrase; verbatim phrases score a bit higher.
            if s >= 1.0:
                verbatim = re.search(r"(?<![a-z0-9])" + re.escape(variant.lower()) + r"(?![a-z0-9])", t_low)
                best = max(best, 1.0 if verbatim else 0.85)
    return best


def resume_skills(resume):
    """The resume's skills plus the ones they imply (PyTorch -> machine learning...),
    minus any the user removed."""
    have = set(resume.skills or [])
    for skill, implies in SKILL_IMPLIES.items():
        if skill in have:
            have |= implies
    return have - set((resume.profile or {}).get("skills_removed") or [])


def tfidf_cosines(doc_blobs, resume_blob):
    """Cosine similarity of each posting to the resume, TF-IDF over the postings + resume.

    Same math as text.TfIdf (the prototype): idf = ln((1+n)/(1+df)) + 1,
    tf = 1 + ln(count), vectors L2-normalized. Vectorized with numpy.
    """
    import numpy as np

    if not doc_blobs:
        return []
    decoded = [decode_terms(b) for b in doc_blobs]
    r_hashes, r_counts, _ = decode_terms(resume_blob)
    lengths = np.array([len(h) for h, _, _ in decoded])
    hashes = np.concatenate([h for h, _, _ in decoded] + [r_hashes])
    counts = np.concatenate([c for _, c, _ in decoded])
    n_doc_terms = len(counts)
    doc_index = np.repeat(np.arange(len(decoded)), lengths)

    # Same as np.unique(hashes, return_inverse=True), ~6x faster (np.sort is SIMD; argsort isn't).
    ordered = np.sort(hashes)
    first = np.empty(len(ordered), dtype=bool)
    first[:1] = True
    np.not_equal(ordered[1:], ordered[:-1], out=first[1:])
    vocab = ordered[first]
    inverse = np.searchsorted(vocab, hashes)
    doc_terms, resume_terms = inverse[:n_doc_terms], inverse[n_doc_terms:]
    n = len(decoded) + 1  # the prototype's corpus is the postings plus the resume
    df = np.bincount(inverse, minlength=len(vocab))
    idf = np.log((1 + n) / (1 + df)) + 1

    doc_weights = (1 + np.log(counts)) * idf[doc_terms]
    norms = np.sqrt(np.bincount(doc_index, weights=doc_weights ** 2, minlength=len(decoded)))
    norms[norms == 0] = 1.0
    r_weights = (1 + np.log(r_counts)) * idf[resume_terms]
    r_norm = np.sqrt((r_weights ** 2).sum()) or 1.0
    r_vec = np.zeros(len(vocab))
    r_vec[resume_terms] = r_weights / r_norm
    dots = np.bincount(doc_index, weights=doc_weights * r_vec[doc_terms], minlength=len(decoded))
    return [float(x) for x in dots / norms]  # plain floats: round() must match the prototype's


def _pay(row):
    lo, hi = row["salary_min"], row["salary_max"]
    if not (lo or hi):
        return None
    return ((lo or hi) + (hi or lo)) / 2


def local_scores(rows, resume, query="", entry_level=False):
    """{posting id: fit dict} for every row (see ROW_FIELDS), scored like the prototype."""
    phrases = split_phrases(query)
    have = resume_skills(resume)
    r_yoe = float(resume.total_yoe or 0)
    cosines = tfidf_cosines([r["match_terms"] for r in rows], resume.match_terms)
    best = max(cosines) if cosines else 1
    mids = sorted(m for m in (_pay(r) for r in rows) if m is not None)

    fits = {}
    for row, cos in zip(rows, cosines):
        desc_length = text_length(row["match_terms"])
        wanted = set(row["skills"] or [])
        overlap = len(wanted & have) / len(wanted) if wanted else 0.3
        score = 60 * (cos / best if best else 0) + 40 * overlap
        min_yoe = row["min_years_experience"]
        if min_yoe is not None and min_yoe > r_yoe + 1:
            score -= min(25, 5 * (min_yoe - r_yoe))
        if desc_length < 200:
            score = min(score, 45)  # title-only postings can't demonstrate a strong fit

        flags = []
        if desc_length == 0:
            flags.append("details unavailable")
        if entry_level and row["experience_level"] == "mid" and min_yoe is None:
            flags.append("level unclear")
        mid = _pay(row)
        fits[row["id"]] = {
            "resume_score": round(max(0, min(100, score)), 1),
            "keyword_score": round(100 * title_match(row["title"], phrases), 1) if phrases else None,
            "salary_score": round(100 * bisect.bisect_right(mids, mid) / len(mids), 1) if mid is not None else 35.0,
            "skills_matched": sorted(wanted & have),
            "skills_missing": sorted(wanted - have)[:10],
            "level": row["experience_level"],
            "flags": flags,
            "clearance": row["clearance"],
            "has_pay": mid is not None,
        }
    return fits


def combine(fits, entry_level=False):
    """Fill in each fit's overall "score" from its parts (the prototype's run_search)."""
    wr, wk, ws = setting("WEIGHT_RESUME"), setting("WEIGHT_KEYWORD"), setting("WEIGHT_SALARY")
    for fit in fits.values():
        k = fit["keyword_score"]
        weights = (wr, wk, ws) if k is not None else (wr, 0.0, ws)  # no keywords to match
        total = (weights[0] + weights[1] + weights[2]) or 1  # not sum(): it rounds differently from the prototype
        score = (weights[0] * fit["resume_score"] + weights[1] * (k or 0) + weights[2] * fit["salary_score"]) / total
        if entry_level:  # explicit new-grad/intern roles beat ones whose level we couldn't tell
            score += 8 if fit["level"] in ("entry", "intern") else -5 if "level unclear" in fit["flags"] else 0
        fit["score"] = round(max(0, min(100, score)), 1)
        fit["flags"] = [f for f in fit["flags"] if f not in ("salary not listed",) and not f.startswith("clearance")]
        if not fit["has_pay"]:
            fit["flags"].append("salary not listed")
        if fit["clearance"]:
            fit["flags"].append(f"clearance: {fit['clearance']}")
    return fits
