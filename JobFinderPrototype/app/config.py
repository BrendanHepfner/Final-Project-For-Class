"""Paths and constants. Everything user-specific lives under data/ (git-ignored)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RESUME_DIR = DATA_DIR / "resumes"
EXPORT_DIR = DATA_DIR / "exports"
DB_PATH = DATA_DIR / "jobfinder.db"
STATIC_DIR = ROOT / "static"
COMPANIES_FILE = Path(__file__).resolve().parent / "companies.json"

for d in (DATA_DIR, RESUME_DIR, EXPORT_DIR):
    d.mkdir(parents=True, exist_ok=True)

USER_AGENT = "JobFinder/0.1 (personal job search tool)"
BOARD_CACHE_HOURS = 6          # how long a company board listing is considered fresh
MAX_DETAIL_FETCHES = 200       # cap on per-search Greenhouse detail requests

DEFAULT_SETTINGS = {
    "llm_provider": "none",            # none | anthropic | openai
    "anthropic_api_key": "",
    "anthropic_model": "claude-opus-5-5",
    "openai_api_key": "",
    "openai_model": "gpt-5",
    "llm_rank_top_k": "30",            # how many top candidates get an LLM fit score
    "weight_resume": "0.6",
    "weight_keyword": "0.3",
    "weight_salary": "0.1",
    "adzuna_app_id": "",
    "adzuna_app_key": "",
    "usajobs_api_key": "",
    "usajobs_email": "",
    "jsearch_api_key": "",
    "enable_remotive": "1",
    "alert_check_minutes": "30",
    "smtp_host": "",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "alert_email_to": "",
}

SECRET_KEYS = {"anthropic_api_key", "openai_api_key", "adzuna_app_key", "usajobs_api_key",
               "jsearch_api_key", "smtp_password"}
