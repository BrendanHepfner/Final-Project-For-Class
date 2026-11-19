"""Save normalized job dicts (see sources.NORMALIZED_KEYS) as JobPosting rows."""
from django.db import transaction
from django.utils import timezone

from ..models import Company, JobPosting, company_key
from .enrich import enrich

# JobPosting fields the fetcher owns. A refresh overwrites these, so edits made in
# admin to a fetched posting only last until its next refresh.
FETCHED_FIELDS = [
    "title", "company", "location", "job_type", "work_arrangement", "description",
    "apply_url", "date_posted", "expires_at", "source", "board_id", "industry",
    "salary_min", "salary_max", "salary_text", "experience_level",
    "min_years_experience", "degree", "degree_required", "clearance",
    "skills", "match_terms",  # reset when the text changes; matching.fill_match_features recomputes
]
LIGHT_FIELDS = ["employer_id", "raw_data"]
# Company fields a job source may fill in (see link_companies).
COMPANY_FIELDS = ["name", "industry", "website", "logo_url", "glassdoor_id", "glassdoor_url", "rating"]

CHUNK = 500


def _cut(value, field):
    limit = JobPosting._meta.get_field(field).max_length
    value = (value or "").strip()
    return value[:limit] if limit else value


def _whole(value):
    try:
        return int(round(float(value))) if value else None
    except (TypeError, ValueError):
        return None


def source_fields(job, board=None):
    """Field values copied straight from the source (no guessing)."""
    return {
        "title": _cut(job.get("title"), "title"),
        "company": _cut(job.get("company"), "company"),
        "location": _cut(job.get("location"), "location"),
        "description": job.get("description") or "",
        "apply_url": job["apply_url"],
        "date_posted": job.get("date_posted"),
        "expires_at": job.get("expires_at"),
        "source": job["source"],
        "board_id": board.pk if board else None,
        "industry": _cut(job.get("industry"), "industry"),
    }


def to_fields(job, board=None):
    """All JobPosting field values for one normalized job dict (enriched first)."""
    enrich(job)
    lo, hi = _whole(job.get("salary_min")), _whole(job.get("salary_max"))
    return {
        **source_fields(job, board),
        "job_type": job["job_type"],
        "work_arrangement": job["work_arrangement"],
        "salary_min": lo,
        "salary_max": hi if hi is not None else lo,
        "salary_text": _cut(job.get("salary_text"), "salary_text"),
        "experience_level": job["experience_level"],
        "min_years_experience": job.get("min_years_experience"),
        "degree": job.get("degree") or "",
        "degree_required": bool(job.get("degree_required")),
        "clearance": _cut(job.get("clearance"), "clearance"),
        "skills": None,
        "match_terms": None,
    }


def link_companies(jobs, board=None):
    """Make sure a Company row exists for every company name in `jobs`.

    Fills blank Company fields from what the source knows (job["employer_info"], the
    board's industry). A Glassdoor rating that comes with a listing always wins, since
    it's the newest. Returns {company_key: company_id}.
    """
    info = {}
    for job in jobs:
        key = company_key(job.get("company"))
        if not key:
            continue
        entry = info.setdefault(key, {"name": _cut(job.get("company"), "company")})
        for field, value in (job.get("employer_info") or {}).items():
            if value not in (None, ""):
                entry[field] = value
        if job.get("industry") and "industry" not in entry:
            entry["industry"] = job["industry"][:100]

    keys = list(info)
    existing = {}
    for start in range(0, len(keys), CHUNK):
        for company in Company.objects.filter(key__in=keys[start:start + CHUNK]):
            existing[company.key] = company

    new, changed = [], []
    for key, fields in info.items():
        company = existing.get(key)
        if company is None:
            new.append(Company(key=key, **fields))
            continue
        dirty = False
        for field, value in fields.items():
            current = getattr(company, field)
            if field == "rating" or current in (None, ""):
                if current != value:
                    setattr(company, field, value)
                    dirty = True
        if dirty:
            changed.append(company)

    with transaction.atomic():
        Company.objects.bulk_create(new, batch_size=CHUNK, ignore_conflicts=True)
        if changed:
            Company.objects.bulk_update(changed, COMPANY_FIELDS, batch_size=200)
    ids = {}
    for start in range(0, len(keys), CHUNK):
        ids.update(Company.objects.filter(key__in=keys[start:start + CHUNK]).values_list("key", "id"))
    return ids


def save_jobs(jobs, board=None, seen_at=None):
    """Create or update a JobPosting for each job dict, matched on external_id.

    Every saved posting gets last_seen=seen_at and is_active=True and is linked to
    its Company. Returns (created, updated) counts. Jobs with no title or apply link
    are skipped.
    """
    seen_at = seen_at or timezone.now()
    url_limit = JobPosting._meta.get_field("apply_url").max_length
    by_id = {}
    for job in jobs:
        if job.get("title") and job.get("apply_url") and len(job["apply_url"]) <= url_limit:
            by_id[job["external_id"][:200]] = job  # a later duplicate wins
    ids = list(by_id)

    existing = {}
    for start in range(0, len(ids), CHUNK):
        for posting in JobPosting.objects.filter(external_id__in=ids[start:start + CHUNK]):
            existing[posting.external_id] = posting

    employers = link_companies(by_id.values(), board)

    new, changed, light = [], [], []
    for external_id, job in by_id.items():
        # Cheap fields: compared and saved without re-running enrichment.
        extra = {
            "employer_id": employers.get(company_key(job.get("company"))),
            "raw_data": job.get("raw_data") or {},
        }
        posting = existing.get(external_id)
        if posting is None:
            new.append(JobPosting(external_id=external_id, first_seen=seen_at,
                                  last_seen=seen_at, is_active=True,
                                  **to_fields(job, board), **extra))
            continue
        # Enrichment is the slow part, so skip it when the source text hasn't changed.
        raw = source_fields(job, board)
        if all(getattr(posting, k) == v for k, v in raw.items()):
            if any(getattr(posting, k) != v for k, v in extra.items()):
                for k, v in extra.items():
                    setattr(posting, k, v)
                light.append(posting)
            continue
        values = {**to_fields(job, board), **extra}
        if any(getattr(posting, k) != v for k, v in values.items()):
            for k, v in values.items():
                setattr(posting, k, v)
            changed.append(posting)

    with transaction.atomic():
        JobPosting.objects.bulk_create(new, batch_size=CHUNK)
        JobPosting.objects.bulk_update(changed, FETCHED_FIELDS + LIGHT_FIELDS, batch_size=200)
        JobPosting.objects.bulk_update(light, LIGHT_FIELDS, batch_size=200)
        for start in range(0, len(ids), CHUNK):
            JobPosting.objects.filter(external_id__in=ids[start:start + CHUNK]).update(
                last_seen=seen_at, is_active=True
            )
    return len(new), len(changed)
