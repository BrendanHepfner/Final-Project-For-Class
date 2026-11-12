"""SQLite storage. One file at data/jobfinder.db; nothing leaves the machine."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH, DEFAULT_SETTINGS

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS personal (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS resumes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    filename TEXT,
    file_path TEXT,
    raw_text TEXT,
    profile_json TEXT,
    parsed_by TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,            -- source:external_id
    source TEXT, company TEXT, title TEXT, location TEXT, remote INTEGER,
    url TEXT, description TEXT, posted_at TEXT,
    salary_min REAL, salary_max REAL, salary_text TEXT,
    employment_type TEXT, min_yoe REAL, degree TEXT, degree_required INTEGER,
    level TEXT, industry TEXT, clearance TEXT,
    has_details INTEGER DEFAULT 0,
    fetched_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON jobs(company);

CREATE TABLE IF NOT EXISTS board_cache (board TEXT PRIMARY KEY, fetched_at TEXT, job_count INTEGER, error TEXT);

CREATE TABLE IF NOT EXISTS fit_cache (
    resume_id INTEGER, job_id TEXT, provider TEXT, score REAL, summary TEXT,
    matched TEXT, missing TEXT, created_at TEXT,
    PRIMARY KEY (resume_id, job_id, provider)
);

CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT, params_json TEXT, resume_id INTEGER,
    alert_enabled INTEGER DEFAULT 1, interval_hours REAL DEFAULT 24,
    last_run TEXT, created_at TEXT
);

CREATE TABLE IF NOT EXISTS search_hits (
    search_id INTEGER, job_id TEXT, score REAL, first_seen TEXT, seen INTEGER DEFAULT 0,
    PRIMARY KEY (search_id, job_id)
);

CREATE TABLE IF NOT EXISTS applications (
    job_id TEXT PRIMARY KEY, status TEXT, notes TEXT, resume_id INTEGER, updated_at TEXT,
    title TEXT, company TEXT, location TEXT, url TEXT, salary_text TEXT   -- snapshot; boards delete closed jobs
);

CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT, label TEXT, text TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


_conn = _connect()


@contextmanager
def tx():
    with _lock:
        try:
            yield _conn
            _conn.commit()
        except Exception:
            _conn.rollback()
            raise


def init():
    with tx() as c:
        c.executescript(SCHEMA)
        for k, v in DEFAULT_SETTINGS.items():
            c.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
        if not c.execute("SELECT 1 FROM answers LIMIT 1").fetchone():
            for label, text in DEFAULT_ANSWERS:
                c.execute("INSERT INTO answers(label, text) VALUES (?, ?)", (label, text))


DEFAULT_ANSWERS = [
    ("Work authorization", "I am a U.S. citizen and am authorized to work in the United States without sponsorship."),
    ("Sponsorship", "No, I do not now or in the future require visa sponsorship."),
    ("Relocation", "Yes, I am open to relocating for this role."),
    ("Start date", "I am available to start after graduation."),
]


def rows(sql, params=()):
    with _lock:
        return [dict(r) for r in _conn.execute(sql, params).fetchall()]


def row(sql, params=()):
    with _lock:
        r = _conn.execute(sql, params).fetchone()
        return dict(r) if r else None


def execute(sql, params=()):
    with tx() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


# ---- key/value helpers -------------------------------------------------------

def get_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    s.update({r["key"]: r["value"] for r in rows("SELECT key, value FROM settings")})
    return s


def set_settings(values: dict):
    with tx() as c:
        for k, v in values.items():
            if k in DEFAULT_SETTINGS:
                c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)", (k, str(v)))


def get_personal() -> dict:
    return {r["key"]: r["value"] for r in rows("SELECT key, value FROM personal")}


def set_personal(values: dict):
    with tx() as c:
        for k, v in values.items():
            c.execute("INSERT OR REPLACE INTO personal(key, value) VALUES (?, ?)", (k, str(v or "")))


def get_resume(resume_id: int):
    r = row("SELECT * FROM resumes WHERE id = ?", (resume_id,))
    if r:
        r["profile"] = json.loads(r["profile_json"] or "{}")
    return r


def upsert_jobs(jobs: list[dict]):
    """Insert or refresh postings. Keeps existing description if the new copy has none."""
    if not jobs:
        return
    cols = ["id", "source", "company", "title", "location", "remote", "url", "description", "posted_at",
            "salary_min", "salary_max", "salary_text", "employment_type", "min_yoe", "degree",
            "degree_required", "level", "industry", "clearance", "has_details", "fetched_at"]
    placeholders = ",".join("?" for _ in cols)
    updates = ",".join(
        "fetched_at=excluded.fetched_at" if c == "fetched_at" else
        f"{c}=CASE WHEN excluded.has_details >= jobs.has_details THEN excluded.{c} ELSE jobs.{c} END"
        for c in cols if c != "id")
    sql = f"INSERT INTO jobs({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}"
    with tx() as c:
        c.executemany(sql, [[j.get(k) for k in cols] for j in jobs])
