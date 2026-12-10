"""The pairing score: how well each search result fits the user's resume.

Same formula as the prototype (app/search.py, _score and run_search), 0-100:

    score = 0.6 * resume_score + 0.3 * keyword_score + 0.1 * salary_score
            (+8 for intern/entry postings, -5 for "level unclear", when searching entry-level only)

    resume_score  = 60 * similarity / best similarity in the results   (resume vs. posting text:
                                         semantic vectors, or the prototype's TF-IDF without them)
                  + 40 * share of the posting's skills the resume has
                  - up to 25 when the posting wants more years than the resume shows (+1 grace)
                  capped at 45 when the posting has (almost) no description
    keyword_score = 100 * how well the title matches the search keywords
    salary_score  = pay percentile among results that list pay (35 if not listed)

The weights are settings (JOB_FETCH, see conf.py).

With semantic matching (semantic.py) the similarity is how much closer in meaning the posting
is to the resume than a typical posting is. Without it (JOB_FETCH["SEMANTIC_MATCHING"] = False,
or before refresh_jobs has downloaded the model) it is the prototype's TF-IDF cosine.

Unlike the prototype, the whole result set is scored at once with numpy, from the match
index (index.py). Word rarity (the IDF in TF-IDF) is measured over every open posting, not
just the results, so a filtered search can differ slightly from the prototype. With no
filters the numbers are the same.
"""
import math
import re
from collections.abc import Mapping

from ..scraper.conf import setting
from .index import pack_skills, unpack_skills
from .text import STOPWORDS, TOKEN_RE, split_phrases, stem, stems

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

def title_matches(titles, phrases):
    """How well each title matches the search phrases: 1.0 for a verbatim phrase, 0.85 when
    every word of one is there, else 0."""
    variants = []
    for phrase in phrases:
        for variant in [phrase] + TITLE_SYNONYMS.get(phrase.lower(), []):
            low = variant.lower()
            verbatim = re.compile(r"(?<![a-z0-9])" + re.escape(low) + r"(?![a-z0-9])")
            words = [stem(t) for t in TOKEN_RE.findall(low) if t not in STOPWORDS]
            variants.append((low, verbatim, words))
    scores = []
    for title in titles:
        low = (title or "").lower()
        best, title_stems = 0.0, None
        for text, verbatim, words in variants:
            # The "in" checks are fast and rule out nearly every title.
            if text in low and verbatim.search(low):
                best = 1.0
                break
            if words and not best and all(w in low for w in words):
                title_stems = set(stems(title)) if title_stems is None else title_stems
                if title_stems.issuperset(words):
                    best = 0.85
        scores.append(best)
    return scores


def resume_skills(resume):
    """The resume's skills plus the ones they imply (PyTorch -> machine learning...),
    minus any the user removed."""
    have = set(resume.skills or [])
    for skill, implies in SKILL_IMPLIES.items():
        if skill in have:
            have |= implies
    return have - set((resume.profile or {}).get("skills_removed") or [])


class Fits(Mapping):
    """{posting id: fit dict} for a result set.

    The scores are computed for every posting at once. The details of a posting (its
    skills, flags...) are only worked out when that posting is looked up, since a page
    shows 25 of them.
    """

    def __init__(self, columns, have, entry_level, resume, keyword, salary, total):
        self.columns, self.have, self.entry_level = columns, have, entry_level
        self.resume, self.keyword, self.salary, self.total = resume, keyword, salary, total
        self._totals = total.tolist()
        self._rows = {pk: i for i, pk in enumerate(columns.ids.tolist())}

    def __len__(self):
        return len(self._rows)

    def __iter__(self):
        return iter(self._rows)

    def __contains__(self, pk):
        return pk in self._rows

    def score(self, pk):
        """Just the overall score (no details), for sorting. -1 if the posting is gone."""
        row = self._rows.get(pk)
        return -1 if row is None else self._totals[row]

    def __getitem__(self, pk):
        i = self._rows[pk]
        c = self.columns
        wanted = unpack_skills(c.skills[i])
        has_pay = not math.isnan(c.pay[i])
        flags = []
        if c.desc_length[i] == 0:
            flags.append("details unavailable")
        if self.entry_level and c.levels[i] == "mid" and math.isnan(c.min_years[i]):
            flags.append("level unclear")
        if not has_pay:
            flags.append("salary not listed")
        if c.clearances[i]:
            flags.append(f"clearance: {c.clearances[i]}")
        return {
            "score": float(self.total[i]),
            "resume_score": float(self.resume[i]),
            "keyword_score": float(self.keyword[i]) if self.keyword is not None else None,
            "salary_score": float(self.salary[i]),
            "skills_matched": sorted(wanted & self.have),
            "skills_missing": sorted(wanted - self.have)[:10],
            "level": c.levels[i],
            "flags": flags,
            "clearance": c.clearances[i],
            "has_pay": has_pay,
        }


def _rounded(values):
    """round(v, 1) for every value."""
    import numpy as np

    tenths = values * 10
    rounded = np.rint(tenths) / 10
    # Near a tie numpy can round the other way from Python (and so from the prototype).
    for i in np.flatnonzero(np.abs(tenths - np.floor(tenths) - 0.5) < 1e-6).tolist():
        rounded[i] = round(float(values[i]), 1)
    return rounded


def score_columns(columns, cosines, resume, query="", entry_level=False):
    """Fits for every posting in `columns` (index.Columns), scored like the prototype."""
    import numpy as np

    n = len(columns.ids)
    have = resume_skills(resume)
    r_yoe = float(resume.total_yoe or 0)
    best = cosines.max() if n else 0

    wanted = np.bitwise_count(columns.skills).sum(axis=1)
    matched = np.bitwise_count(columns.skills & pack_skills([have])[0]).sum(axis=1)
    overlap = np.where(wanted > 0, matched / np.maximum(wanted, 1), 0.3)
    score = 60 * (cosines / best if best else np.zeros(n)) + 40 * overlap
    short = columns.min_years > r_yoe + 1  # False where no years are listed (nan)
    score = score - np.where(short, np.minimum(25, 5 * (columns.min_years - r_yoe)), 0)
    # Title-only postings can't demonstrate a strong fit.
    score = np.where(columns.desc_length < 200, np.minimum(score, 45), score)
    resume_scores = _rounded(np.clip(score, 0, 100))

    has_pay = ~np.isnan(columns.pay)
    paid = np.sort(columns.pay[has_pay])
    salary = np.full(n, 35.0)
    if len(paid):
        salary[has_pay] = 100 * np.searchsorted(paid, columns.pay[has_pay], side="right") / len(paid)
    salary_scores = _rounded(salary)

    phrases = split_phrases(query)
    keyword_scores = _rounded(100 * np.array(title_matches(columns.titles, phrases), dtype=float)) if phrases else None

    wr, wk, ws = setting("WEIGHT_RESUME"), setting("WEIGHT_KEYWORD"), setting("WEIGHT_SALARY")
    if keyword_scores is None:  # no keywords to match
        wk = 0.0
    total = (wr * resume_scores + wk * (0.0 if keyword_scores is None else keyword_scores)
             + ws * salary_scores) / ((wr + wk + ws) or 1)
    if entry_level:  # explicit new-grad/intern roles beat ones whose level we couldn't tell
        levels = columns.levels
        unclear = (levels == "mid") & np.isnan(columns.min_years)
        explicit = (levels == "entry") | (levels == "intern")
        total = total + np.where(explicit, 8, np.where(unclear, -5, 0))
    return Fits(columns, have, entry_level, resume_scores, keyword_scores, salary_scores,
                _rounded(np.clip(total, 0, 100)))
