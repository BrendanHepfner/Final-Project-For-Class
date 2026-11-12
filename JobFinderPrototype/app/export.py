"""'Bring your own LLM' exports: folders a user can drag into ChatGPT, Claude.ai, Gemini, etc."""
import json
import re
from datetime import datetime

from . import db
from .config import EXPORT_DIR
from .resume import PROFILE_SCHEMA


def _folder(name: str):
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-")[:40] or "export"
    d = EXPORT_DIR / f"{datetime.now():%Y%m%d-%H%M%S}-{slug}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _profile_md(profile: dict) -> str:
    out = [f"# {profile.get('name','')}", profile.get("summary", ""), "",
           "## Skills", ", ".join(profile.get("skills", [])), "", "## Experience"]
    for e in profile.get("experience", []):
        out.append(f"### {e.get('title','')} - {e.get('company','')} ({e.get('start','')} - {e.get('end','')})")
        out.extend(f"- {b}" for b in e.get("bullets", []))
    out.append("\n## Projects")
    for p in profile.get("projects", []):
        out.append(f"### {p.get('name','')}\n{p.get('description','')}\nTech: {', '.join(p.get('tech', []))}")
    out.append("\n## Education")
    for ed in profile.get("education", []):
        out.append(f"- {ed.get('degree','')} {ed.get('field','')}, {ed.get('school','')} {ed.get('end','')} "
                   f"GPA {ed.get('gpa','')}")
    out.append(f"\nTotal years of experience: {profile.get('total_yoe', 0)}")
    return "\n".join(out)


def export_search(params: dict, resume_id: int | None, results: list[dict]) -> str:
    d = _folder("jobs-" + (params.get("title_keywords") or "search"))
    resume = db.get_resume(resume_id) if resume_id else None
    ids = [r["id"] for r in results]
    full = {j["id"]: j for j in db.rows(f"SELECT * FROM jobs WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}

    jobs_md = []
    jobs_json = []
    for i, r in enumerate(results, 1):
        j = full.get(r["id"], {})
        jobs_json.append({**r, "description": j.get("description", "")})
        jobs_md.append(
            f"## Job {i}: {r['title']} - {r['company']}\n- id: {r['id']}\n- location: {r['location']}\n"
            f"- salary: {r.get('salary_text') or 'not listed'}\n- min YOE: {r.get('min_yoe') if r.get('min_yoe') is not None else 'not listed'}\n"
            f"- link: {r['url']}\n\n{j.get('description') or '(no description available)'}\n")
    (d / "jobs.md").write_text("\n\n---\n\n".join(jobs_md), encoding="utf-8")
    (d / "jobs.json").write_text(json.dumps(jobs_json, indent=2, ensure_ascii=False), encoding="utf-8")
    if resume:
        (d / "resume.md").write_text(_profile_md(resume["profile"]), encoding="utf-8")
        (d / "resume_raw.txt").write_text(resume.get("raw_text") or "", encoding="utf-8")

    (d / "PROMPT.md").write_text(f"""# Instructions for the AI assistant

I'm a student job hunting before graduation. Attached are my resume (`resume.md`, `resume_raw.txt`)
and {len(results)} job postings (`jobs.md`). My search: {json.dumps({k: v for k, v in params.items() if v}, ensure_ascii=False)}

Please:
1. Rate how well I fit each job from 0-100, weighing hard requirements (years of experience, degree,
   must-have skills, clearance) more than nice-to-haves.
2. Rank the jobs with this blend: 60% resume fit, 30% match to my keywords, 10% salary.
3. Give me a table: rank, job id, title, company, fit score, one-line reason, biggest gap.
4. For my top 5, list 2-3 resume bullet tweaks that would strengthen my application.

Be honest about weak fits.
""", encoding="utf-8")
    return str(d)


def export_resume_for_parsing(resume_id: int) -> str:
    resume = db.get_resume(resume_id)
    if not resume:
        raise ValueError("Resume not found")
    d = _folder("resume-" + resume["name"])
    (d / "resume.txt").write_text(resume.get("raw_text") or "", encoding="utf-8")
    (d / "PROMPT.md").write_text(f"""# Instructions for the AI assistant

Convert the attached resume (`resume.txt`) into JSON that matches this JSON Schema exactly.
Copy text faithfully, don't invent anything, use "" or [] for missing fields, and give total_yoe as
years of professional experience (count internships by their actual length).

Reply with only the JSON so I can paste it back into my JobFinder app.

```json
{json.dumps(PROFILE_SCHEMA, indent=2)}
```
""", encoding="utf-8")
    return str(d)
