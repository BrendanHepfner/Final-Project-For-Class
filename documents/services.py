"""Creating and updating resumes. Views and tests call these; keep logic out of views."""
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import parsing
from .models import Resume


class ResumeError(Exception):
    pass


def primary_resume(user):
    if not getattr(user, "is_authenticated", False):
        return None
    return Resume.objects.filter(user=user).order_by("-is_primary", "-created_at").first()


def create_resume(user, upload, name=""):
    """Save an uploaded file, extract its text, parse it and index it. Raises ResumeError."""
    filename = upload.name or "resume"
    if not filename.lower().endswith(parsing.ALLOWED_EXTENSIONS):
        raise ResumeError("Upload a PDF, DOCX, or TXT resume.")
    if upload.size > settings.RESUME_MAX_BYTES:
        raise ResumeError(f"That file is too big (limit {settings.RESUME_MAX_BYTES // (1024 * 1024)} MB).")
    try:
        text = parsing.extract_text(upload, filename)
    except parsing.UnreadableResume as e:
        raise ResumeError(str(e)) from e
    if not text.strip():
        raise ResumeError("No text found in that file (is it a scanned image?). Try a DOCX or text PDF.")
    upload.seek(0)

    resume = Resume(
        user=user, name=(name or filename.rsplit(".", 1)[0])[:200], filename=filename[:255],
        raw_text=text, profile=parsing.parse(text), parser_version=parsing.PARSER_VERSION,
        is_primary=not Resume.objects.filter(user=user).exists(),
    )
    resume.rebuild_match_fields()
    resume.file.save(filename, upload, save=False)
    resume.save()
    seed_user_profile(user, resume)
    return resume


def reparse(resume):
    """Parse the stored text again (e.g. after a parser update). Drops manual edits."""
    resume.profile = parsing.parse(resume.raw_text)
    resume.parser_version, resume.edited = parsing.PARSER_VERSION, False
    _save_profile_change(resume)


def update_profile(resume, profile):
    resume.profile, resume.edited = parsing.normalize(profile), True
    _save_profile_change(resume)


MAX_SKILL_LENGTH = 60


def set_skill(resume, skill, have):
    """Add a skill to the resume (have=True) or say the user doesn't have it (have=False).

    Used by the clickable skill chips in search. A removed skill stays out of match scores
    even if the resume text mentions it or another skill implies it; adding it back (here
    or by typing it on the resume page) undoes that. Returns the cleaned skill name.
    """
    skill = " ".join((skill or "").split()).lower()[:MAX_SKILL_LENGTH]
    if not skill:
        raise ResumeError("No skill given.")
    p = dict(resume.profile or {})
    skills = [s for s in p.get("skills") or [] if s.lower() != skill]
    removed = [s for s in p.get("skills_removed") or [] if s != skill]
    if have:
        skills.append(skill)
    else:
        removed.append(skill)
    p["skills"], p["skills_removed"] = skills, sorted(removed)
    update_profile(resume, p)
    return skill


def _save_profile_change(resume):
    resume.rebuild_match_fields()
    resume.save()
    if resume.is_primary:
        seed_user_profile(resume.user, resume)


def make_primary(resume):
    with transaction.atomic():
        Resume.objects.filter(user=resume.user).exclude(pk=resume.pk).update(is_primary=False)
        resume.is_primary = True
        resume.save(update_fields=["is_primary"])
    seed_user_profile(resume.user, resume)


def delete_resume(resume):
    user, was_primary = resume.user, resume.is_primary
    resume.file.delete(save=False)
    resume.delete()
    if was_primary:
        nxt = Resume.objects.filter(user=user).order_by("-created_at").first()
        if nxt:
            make_primary(nxt)
        else:
            user.resume, user.resume_text, user.resume_uploaded_at = None, "", None
            user.save(update_fields=["resume", "resume_text", "resume_uploaded_at"])


def seed_user_profile(user, resume):
    """Keep the user's resume fields pointing at their primary resume, and fill in any
    empty profile fields from it (the prototype's _seed_personal). Never overwrites
    something the user typed."""
    if not resume.is_primary:
        return
    p = resume.profile or {}
    changed = {"resume", "resume_text", "resume_uploaded_at"}
    user.resume = resume.file.name
    user.resume_text = resume.raw_text
    user.resume_uploaded_at = resume.created_at or timezone.now()

    def fill(field, value, limit=None):
        if value and not getattr(user, field):
            setattr(user, field, value[:limit] if limit and isinstance(value, str) else value)
            changed.add(field)

    names = (p.get("name") or "").split()
    if len(names) >= 2:
        fill("first_name", names[0], 150)
        fill("last_name", " ".join(names[1:]), 150)
    fill("email", p.get("email"), 254)
    fill("phone_number", p.get("phone"), 20)
    for field, key in (("linkedin_url", "linkedin"), ("github_url", "github"), ("portfolio_url", "website")):
        url = p.get(key) or ""
        if url and not url.startswith("http"):
            url = "https://" + url
        fill(field, url, 200)
    place = [x.strip() for x in (p.get("location") or "").split(",") if x.strip()]
    if place:
        fill("city", place[0], 100)
        if len(place) > 1:
            fill("state", place[1], 100)
    edu = (p.get("education") or [{}])[0] or {}
    fill("school", edu.get("school"), 200)
    fill("degree", edu.get("degree"), 100)
    fill("major", edu.get("field"), 100)
    jobs = p.get("experience") or []
    if jobs:
        fill("current_job_title", jobs[0].get("title"), 150)
    if resume.total_yoe and user.years_of_experience is None:
        user.years_of_experience = int(round(resume.total_yoe))
        changed.add("years_of_experience")
    fill("summary", p.get("summary"))
    fill("skills", list(p.get("skills") or []))
    user.save(update_fields=sorted(changed))
