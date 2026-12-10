"""The match index: everything needed to score every open posting, kept in memory.

Built from JobPosting.skills / match_terms (features.py) and saved to match_index.npz next
to the database, so a restart loads it in a moment instead of rebuilding it (a few seconds).

Keeping it up to date: MatchIndexState holds a random token. mark_changed() replaces the
token whenever postings change, and an index with a different token is out of date. Small
databases rebuild right away; large ones keep answering from the old index while a
background thread builds the new one. Postings the index doesn't have yet are scored
from their rows (see __init__.py).
"""
import json
import logging
import os
import threading
import uuid
import zipfile
from pathlib import Path

from django.db import close_old_connections, connection

from .text import SKILL_LIST, decode_terms, text_length

log = logging.getLogger("jobfinder.matching")

FORMAT = 2  # change this when the saved arrays change, so old files are ignored
FILE_NAME = "match_index.npz"
REBUILD_NOW_LIMIT = 2000  # with fewer postings than this, rebuild while the page waits

SKILL_COLUMN = {skill: i for i, skill in enumerate(SKILL_LIST)}

# What scoring needs from each posting (JobPosting values()).
ROW_FIELDS = ("id", "title", "salary_min", "salary_max", "min_years_experience",
              "experience_level", "clearance", "skills", "match_terms")


def _pay(row):
    lo, hi = row["salary_min"], row["salary_max"]
    if not (lo or hi):
        return float("nan")
    return ((lo or hi) + (hi or lo)) / 2


def pack_skills(skill_sets):
    """One row of bits per skill set (bit = position in SKILL_LIST), as uint64 words."""
    import numpy as np

    bits = np.zeros((len(skill_sets), -(-len(SKILL_LIST) // 64) * 64), dtype=bool)
    for i, skills in enumerate(skill_sets):
        bits[i, [SKILL_COLUMN[s] for s in skills or () if s in SKILL_COLUMN]] = True
    return np.packbits(bits, axis=1).view(np.uint64)


def unpack_skills(words):
    """The skills in one row of pack_skills()."""
    import numpy as np

    return {SKILL_LIST[i] for i in np.unpackbits(words.view(np.uint8)).nonzero()[0].tolist()}


def _objects(values):
    import numpy as np

    array = np.empty(len(values), dtype=object)
    array[:] = values
    return array


class Columns:
    """Postings as numpy columns. TEXT columns hold Python strings."""

    ARRAYS = ("ids", "pay", "min_years", "desc_length", "skills")
    TEXT = ("titles", "levels", "clearances")

    def __init__(self, **columns):
        self.__dict__.update(columns)

    @classmethod
    def from_rows(cls, rows):
        import numpy as np

        years = [r["min_years_experience"] for r in rows]
        return cls(
            ids=np.array([r["id"] for r in rows], dtype=np.int64),
            pay=np.array([_pay(r) for r in rows], dtype=float),  # nan = not listed
            min_years=np.array([float("nan") if y is None else y for y in years], dtype=float),
            desc_length=np.array([text_length(r["match_terms"]) for r in rows], dtype=np.int64),
            skills=pack_skills([r["skills"] for r in rows]),
            titles=_objects([r["title"] for r in rows]),
            levels=_objects([r["experience_level"] for r in rows]),
            clearances=_objects([r["clearance"] for r in rows]),
        )

    def take(self, positions):
        """The postings at `positions` (a numpy array), in that order."""
        return Columns(**{n: getattr(self, n)[positions] for n in self.ARRAYS + self.TEXT})

    def extend(self, other):
        import numpy as np

        return Columns(**{n: np.concatenate([getattr(self, n), getattr(other, n)])
                          for n in self.ARRAYS + self.TEXT})


class MatchIndex:
    """Columns plus an inverted term index of every open posting (sorted by id).

    terms            sorted term hashes
    starts           postings of terms[t] are docs[starts[t]:starts[t + 1]]
    docs, counts     which posting (a row of `columns`), and how often it has the term
    norms_sq         each posting's squared TF-IDF length, before the resume is added
    vectors          each posting's semantic vector (a row per posting, semantic.py), or None
                     when the index was built without the model; vector_model names the model
    """

    ARRAYS = ("terms", "starts", "docs", "counts", "norms_sq")

    def __init__(self, database, token, columns, vectors=None, vector_model=None, **arrays):
        self.database, self.token, self.columns = database, token, columns
        self.vectors, self.vector_model = vectors, vector_model
        self.__dict__.update(arrays)

    # ------------------------------------------------------------ building

    @classmethod
    def build(cls):
        import numpy as np

        from ..models import JobPosting

        # Read the token first: a change made while we build then still counts as a change.
        database, token = current_state()
        rows = list(JobPosting.objects.filter(
            is_active=True, duplicate_of__isnull=True, skills__isnull=False, match_terms__isnull=False,
        ).order_by("pk").values(*ROW_FIELDS))
        for row in rows:
            row["match_terms"] = bytes(row["match_terms"])
        columns = Columns.from_rows(rows)

        decoded = [decode_terms(r.pop("match_terms")) for r in rows]
        lengths = np.array([len(h) for h, _, _ in decoded], dtype=np.int64)
        hashes = np.concatenate([h for h, _, _ in decoded] or [np.empty(0, dtype=np.int64)])
        counts = np.concatenate([c for _, c, _ in decoded] or [np.empty(0)]).astype(np.uint16)
        del decoded, rows
        docs = np.repeat(np.arange(len(lengths), dtype=np.int32), lengths)
        # Same as np.unique(hashes), faster (np.sort is SIMD).
        ordered = np.sort(hashes)
        first = np.ones(len(ordered), dtype=bool)
        np.not_equal(ordered[1:], ordered[:-1], out=first[1:])
        terms = ordered[first]
        term_of = np.searchsorted(terms, hashes).astype(np.int32)
        del hashes, ordered, first
        df = np.bincount(term_of, minlength=len(terms))
        starts = np.concatenate([np.zeros(1, dtype=np.int64), np.cumsum(df)])
        weights = (1 + np.log(counts.astype(float))) * cls._idf(len(lengths), df)[term_of]
        norms_sq = np.bincount(docs, weights=weights ** 2, minlength=len(lengths)).astype(float)
        del weights
        order = np.argsort(term_of, kind="stable")  # group the entries by term
        vectors, vector_model = cls._vectors(columns.ids)
        return cls(database, token, columns, vectors=vectors, vector_model=vector_model, terms=terms,
                   starts=starts, docs=docs[order], counts=counts[order], norms_sq=norms_sq)

    @staticmethod
    def _vectors(ids):
        """(semantic vector of each posting in `ids`, the model's name), or (None, None) when
        there's no model. About a second for 80,000 postings."""
        import numpy as np
        from django.db.models.functions import Substr

        from ..models import JobPosting
        from . import semantic

        model = semantic.get_model()
        if model is None:
            return None, None
        vectors = np.zeros((len(ids), semantic.encode(model, ["job"]).shape[1]), dtype=np.float32)
        batch, texts = [], []

        def add_batch():
            # Looked up by id: a posting that changed since `ids` was read is skipped (and its
            # row stays all zeros, "similar to nothing"), so rows never get out of step.
            at, known = _search(ids, np.array(batch, dtype=np.int64))
            vectors[at[known]] = semantic.encode(model, texts)[known]
            batch.clear()
            texts.clear()

        rows = (JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True, skills__isnull=False,
                                          match_terms__isnull=False)
                .order_by("pk").annotate(head=Substr("description", 1, semantic.TEXT_CHARS))
                .values_list("pk", "title", "head"))
        for pk, title, head in rows.iterator(chunk_size=2000):
            batch.append(pk)
            texts.append(semantic.posting_text(title, head))
            if len(batch) >= 4000:
                add_batch()
        if batch:
            add_batch()
        return vectors, semantic.wanted_model()

    # ------------------------------------------------------------ the file

    def save(self, path):
        import numpy as np

        meta = {"format": FORMAT, "database": self.database, "token": self.token, "skills": SKILL_LIST,
                "vector_model": self.vector_model,
                **{n: getattr(self.columns, n).tolist() for n in Columns.TEXT}}
        # Half precision on disk (half the size); the scores don't change in their shown precision.
        vectors = {} if self.vectors is None else {"vectors": self.vectors.astype(np.float16)}
        temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(temp, "wb") as f:
                np.savez(f, meta=np.frombuffer(json.dumps(meta).encode(), dtype=np.uint8),
                         **{n: getattr(self, n) for n in self.ARRAYS},
                         **{n: getattr(self.columns, n) for n in Columns.ARRAYS}, **vectors)
            os.replace(temp, path)  # all at once, so a reader never sees half a file
        finally:
            temp.unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        """The saved index, or None if there isn't a usable one."""
        import numpy as np

        try:
            with np.load(path) as data:
                meta = json.loads(data["meta"].tobytes())
                if meta["format"] != FORMAT or meta["skills"] != SKILL_LIST:
                    return None
                columns = Columns(**{n: data[n] for n in Columns.ARRAYS}, **{n: _objects(meta[n]) for n in Columns.TEXT})
                # Single precision in memory: numpy multiplies it ~50x faster than half.
                vectors = data["vectors"].astype(np.float32) if "vectors" in data.files else None
                return cls(meta["database"], meta["token"], columns, vectors=vectors,
                           vector_model=meta.get("vector_model") if vectors is not None else None,
                           **{n: data[n] for n in cls.ARRAYS})
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            log.warning("ignoring unreadable match index %s", path, exc_info=True)
            return None

    # ------------------------------------------------------------ using it

    @staticmethod
    def _idf(n_docs, df):
        import numpy as np

        # The prototype's formula, where n counts the postings plus the resume.
        return np.log((2 + n_docs) / (1 + df)) + 1

    def _find(self, hashes):
        """(position in self.terms, whether it is really there) for each hash."""
        return _search(self.terms, hashes)

    def locate(self, ids):
        """(row of each posting id, whether the index has that id) as numpy arrays."""
        return _search(self.columns.ids, ids)

    def _doc_frequency(self, hashes):
        import numpy as np

        at, known = self._find(hashes)
        df = np.zeros(len(hashes), dtype=np.int64)
        df[known] = self.starts[at[known] + 1] - self.starts[at[known]]
        return df

    def cosines(self, resume_blob, extra_blobs=()):
        """TF-IDF cosine similarity to the resume: (array over the index's postings,
        array over extra_blobs, which are postings the index doesn't have).

        Only the resume's own terms are looked up. Each one's idf is a little lower than in
        norms_sq (the resume is one more document that has it), so the norms are corrected.
        """
        import numpy as np

        n = len(self.norms_sq)
        hashes, counts, _ = decode_terms(resume_blob)
        order = np.argsort(hashes)
        hashes, counts = hashes[order], counts[order]
        df = self._doc_frequency(hashes)
        plain_idf, idf = self._idf(n, df), self._idf(n, df + 1)
        weights = (1 + np.log(counts)) * idf
        weights /= np.sqrt((weights ** 2).sum()) or 1.0

        at, known = self._find(hashes)
        dots, norms_sq = np.zeros(n), self.norms_sq
        if known.any():
            begins, sizes = self.starts[at[known]], df[known]
            docs = np.concatenate([self.docs[b:b + s] for b, s in zip(begins, sizes)])
            tf = 1 + np.log(np.concatenate([self.counts[b:b + s] for b, s in zip(begins, sizes)]).astype(float))
            dots = np.bincount(docs, weights=tf * np.repeat((idf * weights)[known], sizes), minlength=n)
            norms_sq = norms_sq + np.bincount(
                docs, weights=tf ** 2 * np.repeat((idf ** 2 - plain_idf ** 2)[known], sizes), minlength=n)
        # Rounding can leave a tiny number (even below zero) where the length is zero.
        indexed = dots / np.sqrt(np.where(norms_sq > 1e-9, norms_sq, 1.0))

        extra = np.zeros(len(extra_blobs))
        for i, blob in enumerate(extra_blobs):
            d_hashes, d_counts, _ = decode_terms(blob)
            if not len(d_hashes):
                continue
            spot, shared = _search(hashes, d_hashes)
            spot = spot[shared]
            d_idf = self._idf(n, self._doc_frequency(d_hashes))
            d_idf[shared] = idf[spot]
            d_weights = (1 + np.log(d_counts)) * d_idf
            extra[i] = (d_weights[shared] * weights[spot]).sum() / np.sqrt((d_weights ** 2).sum())
        return indexed, extra


def _search(ordered, values):
    """(position in the sorted array, whether it is really there) for each value."""
    import numpy as np

    if not len(ordered):
        return np.zeros(len(values), dtype=np.int64), np.zeros(len(values), dtype=bool)
    at = np.minimum(np.searchsorted(ordered, values), len(ordered) - 1)
    return at, ordered[at] == values


# ---------------------------------------------------------------- keeping it current

_index = None
_lock = threading.Lock()  # held while loading or building
_background = None
_background_lock = threading.Lock()


def current_state():
    """(this database's id, token of its current postings)."""
    from ..models import MatchIndexState

    state, _ = MatchIndexState.objects.get_or_create(pk=1)
    return state.database, state.token


def mark_changed(**kwargs):
    """Call after postings change, so the index is rebuilt. (Also a signal handler.)"""
    from ..models import MatchIndexState, random_token

    MatchIndexState.objects.update_or_create(pk=1, defaults={"token": random_token()})


def file_path():
    """Where the index is saved, or None for an in-memory database (the tests)."""
    if connection.is_in_memory_db():
        return None
    return Path(connection.settings_dict["NAME"]).resolve().parent / FILE_NAME


def lacks_vectors(index):
    """True when this process has the semantic model but the index has no vectors from it.
    Rebuilding the index adds them."""
    from . import semantic

    wanted = semantic.wanted_model()
    return bool(wanted) and index.vector_model != wanted and semantic.get_model() is not None


def _same_database(index, database):
    # Another database's index would give its scores to the wrong postings.
    return index is not None and index.database == database


def _make_current():
    """Install an index that matches the database: the one we have or the saved one if
    they are current, else a new one (which is saved). The caller holds _lock."""
    global _index
    state = current_state()
    if _index is not None and (_index.database, _index.token) == state and not lacks_vectors(_index):
        return _index
    path = file_path()
    saved = MatchIndex.load(path) if path else None
    if saved is not None and (saved.database, saved.token) == state and not lacks_vectors(saved):
        _index = saved
        return _index
    _index = MatchIndex.build()
    if path:
        try:
            _index.save(path)
        except OSError:  # read-only folder, or another process has the file open
            log.warning("could not save the match index", exc_info=True)
    return _index


def refresh_index():
    """Bring the index up to date now, and wait for it."""
    with _lock:
        return _make_current()


def _refresh_in_background():
    """Start bringing the index up to date, unless that's already happening. During a
    refresh, wait for it: its process builds and saves the index, so we only have to load it."""
    global _background
    from ..scraper import is_refreshing

    if is_refreshing():
        return

    def run():
        try:
            close_old_connections()
            refresh_index()
        except Exception:
            log.exception("match index rebuild failed")
        finally:
            connection.close()  # this thread's own DB connection

    with _background_lock:
        if _background is None or not _background.is_alive():
            _background = threading.Thread(target=run, name="match-index", daemon=True)
            _background.start()


def get_index():
    """The index to score with. Waits for a build only when there is nothing usable yet
    (first run) or the database is small."""
    global _index
    database, token = current_state()
    index = _index
    if not _same_database(index, database):
        with _lock:
            path = file_path()
            if not _same_database(_index, database) and path:
                _index = MatchIndex.load(path)
            if not _same_database(_index, database):
                _make_current()
            index = _index
    if index.token != token or lacks_vectors(index):
        if len(index.columns.ids) < REBUILD_NOW_LIMIT:
            return refresh_index()
        _refresh_in_background()
    return index
