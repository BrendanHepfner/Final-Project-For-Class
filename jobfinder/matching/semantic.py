"""Meaning-based ("semantic") matching with embedding vectors.

Each posting and resume becomes a list of 256 numbers (a vector) such that texts about the same
kind of work get similar vectors, even when they use different words: "teach kids" is close to
"Elementary School Teacher", and a nursing resume that mentions Epic (the charting software)
isn't close to "Epic Games". The vectors come from a small model (model2vec's potion-base-8M,
30 MB, numpy only) that turns 80,000 postings into vectors in under a second.

It is used in two places, and both fall back to the old behavior when it's unavailable:
  - the match score's resume-fit part uses vector similarity instead of TF-IDF (score.py);
  - a keyword search with few results also lists related postings (views.search_jobs).

The model is downloaded by `refresh_jobs` (which already needs the internet) into models/
next to the database. Pages never download it: until it's there, or with model2vec not
installed, or with JOB_FETCH["SEMANTIC_MATCHING"] = False, matching works exactly as before.
"""
import logging
import os
import shutil
import threading
from pathlib import Path

from django.db import connection

from ..scraper.conf import setting

log = logging.getLogger("jobfinder.matching")

TEXT_CHARS = 2000  # of a description: enough to say what the job is
MODEL_FILES = ("config.json", "model.safetensors", "tokenizer.json")

_lock = threading.Lock()
_loaded = {}   # model name -> model
_failed = {}   # model name -> model file's modified time when loading failed (retried if it changes)


def wanted_model():
    """Name of the model to use, or None when semantic matching is turned off."""
    return setting("SEMANTIC_MODEL") if setting("SEMANTIC_MATCHING") else None


def model_dir(name):
    """models/<name> next to the database, or None for an in-memory database (the tests)."""
    if connection.is_in_memory_db():
        return None
    return Path(connection.settings_dict["NAME"]).resolve().parent / "models" / name.replace("/", "--")


def _installed(folder):
    return folder is not None and all((folder / f).exists() for f in MODEL_FILES)


def get_model():
    """The model, loaded once per process, or None when semantic matching is off or isn't
    available yet. Never downloads anything."""
    name = wanted_model()
    if not name:
        return None
    if name in _loaded:
        return _loaded[name]
    folder = model_dir(name)
    if not _installed(folder):
        return None
    stamp = (folder / "model.safetensors").stat().st_mtime_ns
    if _failed.get(name) == stamp:
        return None
    with _lock:
        if name not in _loaded:
            try:
                from model2vec import StaticModel

                _loaded[name] = StaticModel.from_pretrained(folder, force_download=False)
            except Exception:  # not installed (ImportError), or a damaged download
                log.warning("semantic matching is off: could not load %s", name, exc_info=True)
                _failed[name] = stamp
                return None
    return _loaded[name]


def download_model(report=None):
    """Download the model if it is wanted and missing. Called by refresh_all. Returns True
    when the model is ready."""
    report = report or (lambda msg: None)
    name = wanted_model()
    folder = model_dir(name) if name else None
    if folder is None:
        return False
    if _installed(folder):
        return True
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        report("  Semantic matching needs model2vec: pip install -r requirements.txt")
        return False
    report(f"  Downloading the semantic matching model ({name}, about 30 MB)...")
    partial = folder.with_name(folder.name + ".partial")
    try:
        snapshot_download(name, local_dir=partial, allow_patterns=list(MODEL_FILES))
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(partial, folder)  # all at once, so a page never loads half a model
    except Exception as e:
        log.warning("could not download %s: %s", name, e)
        report(f"  Could not download {name}: {str(e)[:120]}. Matching works without it.")
        shutil.rmtree(partial, ignore_errors=True)
        return False
    return True


def posting_text(title, description):
    # The title twice: it says the most about the job in the fewest words.
    return f"{title}. {title}. {(description or '')[:TEXT_CHARS]}"


def encode(model, texts):
    """Unit-length float32 vectors, one row per text (all zeros for a text with no words)."""
    import numpy as np

    vectors = np.asarray(model.encode(list(texts)), dtype=np.float32)
    if vectors.ndim == 1:
        vectors = vectors.reshape(len(texts), -1)
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(lengths > 0, lengths, 1)


def resume_vector(model, resume):
    from documents.parsing import profile_text

    return encode(model, [profile_text(resume.profile or {}, resume.raw_text or "")])[0]
