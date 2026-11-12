"""FastAPI app: JSON API under /api, static single-page UI at /."""
import asyncio
import json
import logging
import os
import platform
import shutil
import subprocess
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import alerts, db, export, llm, resume as resume_mod, sources
from .config import EXPORT_DIR, RESUME_DIR, SECRET_KEYS, STATIC_DIR
from .search import run_search

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("jobfinder")

TASKS: dict[str, dict] = {}


@asynccontextmanager
async def lifespan(app):
    db.init()
    bg = [asyncio.create_task(_warm()), asyncio.create_task(alerts.loop())]
    yield
    for t in bg:
        t.cancel()


async def _warm():
    try:
        n = await sources.refresh_boards()
        log.info("refreshed %d company boards", n)
    except Exception as e:
        log.warning("initial board refresh failed: %s", e)


app = FastAPI(title="JobFinder", lifespan=lifespan)


# ---------------------------------------------------------------- settings & personal info

@app.get("/api/settings")
def get_settings():
    s = db.get_settings()
    return {k: ("" if k in SECRET_KEYS else v) for k, v in s.items()} | \
        {f"{k}_set": bool(s.get(k)) for k in SECRET_KEYS} | {"llm_active": llm.provider()}


@app.put("/api/settings")
def put_settings(body: dict):
    clean = {}
    for k, v in body.items():
        if k in SECRET_KEYS and v == "":
            continue  # blank secret field = keep existing
        if k.endswith("_clear") and v:
            clean[k[:-6]] = ""
            continue
        clean[k] = v
    db.set_settings(clean)
    return get_settings()


@app.get("/api/personal")
def get_personal():
    return db.get_personal()


@app.put("/api/personal")
def put_personal(body: dict):
    db.set_personal(body)
    return db.get_personal()


# ---------------------------------------------------------------- resumes

@app.get("/api/resumes")
def list_resumes():
    return db.rows("SELECT id, name, filename, parsed_by, created_at FROM resumes ORDER BY id")


@app.post("/api/resumes")
async def upload_resume(file: UploadFile = File(...), name: str = Form("")):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in (".pdf", ".docx", ".txt", ".md"):
        raise HTTPException(400, "Upload a PDF, DOCX, or TXT resume.")
    rid = db.execute("INSERT INTO resumes(name, filename, created_at) VALUES (?,?,?)",
                     (name or Path(file.filename).stem, file.filename, db.now()))
    dest = RESUME_DIR / f"{rid}{suffix}"
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        text = resume_mod.extract_text(dest)
    except Exception as e:
        db.execute("DELETE FROM resumes WHERE id = ?", (rid,))
        dest.unlink(missing_ok=True)
        raise HTTPException(400, f"Couldn't read that file: {e}")
    if not text.strip():
        db.execute("DELETE FROM resumes WHERE id = ?", (rid,))
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "No text found in that file (is it a scanned image?). Try a DOCX or text PDF.")
    profile, parsed_by = await asyncio.to_thread(resume_mod.parse, text)
    db.execute("UPDATE resumes SET file_path=?, raw_text=?, profile_json=?, parsed_by=? WHERE id=?",
               (str(dest), text, json.dumps(profile), parsed_by, rid))
    _seed_personal(profile)
    return db.get_resume(rid)


def _seed_personal(profile: dict):
    """Fill empty personal-info fields from the first parsed resume."""
    cur = db.get_personal()
    fill = {}
    for k in ("name", "email", "phone", "linkedin", "github", "website", "location"):
        if not cur.get(k) and profile.get(k):
            fill[k] = profile[k]
    if fill:
        db.set_personal(fill)


@app.get("/api/resumes/{rid}")
def get_resume(rid: int):
    r = db.get_resume(rid)
    if not r:
        raise HTTPException(404, "Resume not found")
    return r


@app.put("/api/resumes/{rid}")
def update_resume(rid: int, body: dict):
    if not db.get_resume(rid):
        raise HTTPException(404, "Resume not found")
    if "name" in body:
        db.execute("UPDATE resumes SET name = ? WHERE id = ?", (body["name"], rid))
    if "profile" in body:
        prof = resume_mod.normalize(body["profile"])
        db.execute("UPDATE resumes SET profile_json = ?, parsed_by = COALESCE(?, parsed_by) WHERE id = ?",
                   (json.dumps(prof), body.get("parsed_by"), rid))
        db.execute("DELETE FROM fit_cache WHERE resume_id = ?", (rid,))
    return db.get_resume(rid)


@app.post("/api/resumes/{rid}/reparse")
async def reparse_resume(rid: int):
    r = db.get_resume(rid)
    if not r:
        raise HTTPException(404, "Resume not found")
    profile, parsed_by = await asyncio.to_thread(resume_mod.parse, r["raw_text"] or "")
    db.execute("UPDATE resumes SET profile_json=?, parsed_by=? WHERE id=?", (json.dumps(profile), parsed_by, rid))
    db.execute("DELETE FROM fit_cache WHERE resume_id = ?", (rid,))
    return db.get_resume(rid)


@app.delete("/api/resumes/{rid}")
def delete_resume(rid: int):
    r = db.get_resume(rid)
    if r and r.get("file_path"):
        Path(r["file_path"]).unlink(missing_ok=True)
    db.execute("DELETE FROM resumes WHERE id = ?", (rid,))
    db.execute("DELETE FROM fit_cache WHERE resume_id = ?", (rid,))
    return {"ok": True}


@app.get("/api/resumes/{rid}/file")
def resume_file(rid: int):
    r = db.get_resume(rid)
    if not r or not r.get("file_path") or not Path(r["file_path"]).exists():
        raise HTTPException(404, "File not found")
    return FileResponse(r["file_path"], filename=r["filename"] or Path(r["file_path"]).name)


@app.post("/api/resumes/{rid}/export")
def export_resume(rid: int):
    return {"path": export.export_resume_for_parsing(rid)}


# ---------------------------------------------------------------- search (background task + polling)

def _start_task(coro_factory) -> str:
    tid = uuid.uuid4().hex[:12]
    TASKS[tid] = {"status": "running", "progress": "Starting", "result": None, "error": None}

    def progress(msg):
        TASKS[tid]["progress"] = msg

    async def runner():
        try:
            TASKS[tid]["result"] = await coro_factory(progress)
            TASKS[tid]["status"] = "done"
        except Exception as e:
            log.exception("task failed")
            TASKS[tid]["status"] = "error"
            TASKS[tid]["error"] = str(e)

    asyncio.create_task(runner())
    return tid


@app.post("/api/search")
async def search(body: dict):
    params = body.get("params") or {}
    if not (params.get("title_keywords") or "").strip():
        raise HTTPException(400, "Job title keywords are required.")
    rid = body.get("resume_id")
    use_llm = body.get("use_llm", True)
    tid = _start_task(lambda progress: run_search(params, rid, use_llm, progress))
    return {"task_id": tid}


@app.get("/api/tasks/{tid}")
def task(tid: str):
    t = TASKS.get(tid)
    if not t:
        raise HTTPException(404, "Task not found")
    return t


@app.post("/api/export")
def export_results(body: dict):
    path = export.export_search(body.get("params") or {}, body.get("resume_id"), body.get("results") or [])
    return {"path": path}


@app.post("/api/open_folder")
def open_folder(body: dict):
    p = Path(body.get("path", "")).resolve()
    if EXPORT_DIR.resolve() not in p.parents and p != EXPORT_DIR.resolve():
        raise HTTPException(400, "Can only open export folders")
    if platform.system() == "Windows":
        os.startfile(p)  # noqa: S606 - local desktop app
    elif platform.system() == "Darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])
    return {"ok": True}


@app.get("/api/jobs/{job_id:path}/details")
def job_details(job_id: str):
    j = db.row("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not j:
        raise HTTPException(404, "Job not found")
    return j


COVER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["letter"],
                "properties": {"letter": {"type": "string"}}}


@app.post("/api/jobs/{job_id:path}/cover_letter")
async def cover_letter(job_id: str, body: dict):
    j = db.row("SELECT * FROM jobs WHERE id = ?", (job_id,))
    r = db.get_resume(body.get("resume_id") or 0)
    if not j or not r:
        raise HTTPException(404, "Job or resume not found")
    if not llm.provider():
        raise HTTPException(400, "Cover letters need an LLM API key (Settings).")
    personal = db.get_personal()
    user = (f"<candidate>\n{json.dumps(r['profile'], ensure_ascii=False)}\n</candidate>\n"
            f"<contact>{json.dumps({k: personal.get(k) for k in ('name', 'email', 'phone')})}</contact>\n"
            f"<job>\nTitle: {j['title']}\nCompany: {j['company']}\n{(j['description'] or '')[:9000]}\n</job>")
    system = ("Write a concise, specific cover letter (250-350 words) for this candidate and job. Use only facts "
              "from the candidate's profile; connect 2-3 concrete experiences to the job's requirements. "
              "Plain text, no placeholders except where a fact is genuinely unknown.")
    try:
        out = await asyncio.to_thread(llm.complete_json, system, user, COVER_SCHEMA, 4000, "medium")
    except llm.LLMError as e:
        raise HTTPException(502, str(e))
    return out


# ---------------------------------------------------------------- saved searches & alerts

@app.get("/api/searches")
def list_searches():
    out = db.rows("SELECT * FROM searches ORDER BY id DESC")
    for s in out:
        s["params"] = json.loads(s.pop("params_json") or "{}")
        s["unseen"] = db.row("SELECT COUNT(*) n FROM search_hits WHERE search_id = ? AND seen = 0", (s["id"],))["n"]
    return out


@app.post("/api/searches")
def save_search(body: dict):
    sid = db.execute(
        "INSERT INTO searches(name, params_json, resume_id, alert_enabled, interval_hours, created_at) VALUES (?,?,?,?,?,?)",
        (body.get("name") or body["params"].get("title_keywords"), json.dumps(body["params"]), body.get("resume_id"),
         int(body.get("alert_enabled", 1)), float(body.get("interval_hours") or 24), db.now()))
    return {"id": sid}


@app.put("/api/searches/{sid}")
def update_search(sid: int, body: dict):
    for k in ("name", "alert_enabled", "interval_hours", "resume_id"):
        if k in body:
            db.execute(f"UPDATE searches SET {k} = ? WHERE id = ?", (body[k], sid))
    return {"ok": True}


@app.delete("/api/searches/{sid}")
def delete_search(sid: int):
    db.execute("DELETE FROM searches WHERE id = ?", (sid,))
    db.execute("DELETE FROM search_hits WHERE search_id = ?", (sid,))
    return {"ok": True}


@app.post("/api/searches/{sid}/run")
async def run_saved_search(sid: int):
    tid = _start_task(lambda progress: alerts.run_saved(sid))
    return {"task_id": tid}


@app.get("/api/alerts")
def get_alerts():
    return db.rows("""
        SELECT h.search_id, h.job_id, h.score, h.first_seen, s.name AS search_name,
               j.title, j.company, j.location, j.url, j.salary_text, j.salary_min, j.salary_max
        FROM search_hits h JOIN searches s ON s.id = h.search_id JOIN jobs j ON j.id = h.job_id
        WHERE h.seen = 0 ORDER BY h.first_seen DESC, h.score DESC""")


@app.post("/api/alerts/seen")
def mark_seen(body: dict):
    if body.get("job_id"):
        db.execute("UPDATE search_hits SET seen = 1 WHERE job_id = ?", (body["job_id"],))
    else:
        db.execute("UPDATE search_hits SET seen = 1")
    return {"ok": True}


# ---------------------------------------------------------------- application tracker & saved answers

@app.get("/api/applications")
def list_applications():
    return db.rows("SELECT * FROM applications ORDER BY updated_at DESC")


@app.put("/api/applications/{job_id:path}")
def set_application(job_id: str, body: dict):
    if body.get("status") in (None, "", "none"):
        db.execute("DELETE FROM applications WHERE job_id = ?", (job_id,))
        return {"ok": True}
    cur = db.row("SELECT * FROM applications WHERE job_id = ?", (job_id,)) or {}
    job = db.row("SELECT title, company, location, url, salary_text FROM jobs WHERE id = ?", (job_id,)) or cur
    db.execute("""INSERT OR REPLACE INTO applications
                  (job_id, status, notes, resume_id, updated_at, title, company, location, url, salary_text)
                  VALUES (?,?,?,?,?,?,?,?,?,?)""",
               (job_id, body["status"], body.get("notes", cur.get("notes", "")),
                body.get("resume_id", cur.get("resume_id")), db.now(),
                job.get("title"), job.get("company"), job.get("location"), job.get("url"), job.get("salary_text")))
    return {"ok": True}


@app.get("/api/answers")
def list_answers():
    return db.rows("SELECT * FROM answers ORDER BY id")


@app.post("/api/answers")
def add_answer(body: dict):
    if body.get("id"):
        db.execute("UPDATE answers SET label = ?, text = ? WHERE id = ?", (body["label"], body["text"], body["id"]))
        return {"id": body["id"]}
    return {"id": db.execute("INSERT INTO answers(label, text) VALUES (?, ?)", (body["label"], body["text"]))}


@app.delete("/api/answers/{aid}")
def delete_answer(aid: int):
    db.execute("DELETE FROM answers WHERE id = ?", (aid,))
    return {"ok": True}


# ---------------------------------------------------------------- misc

@app.get("/api/meta")
def meta():
    cos = sources.companies()
    return {
        "industries": sorted({c["industry"] for c in cos} | {"Government"}),
        "companies": len(cos),
        "jobs_cached": db.row("SELECT COUNT(*) n FROM jobs")["n"],
        "boards": db.rows("SELECT * FROM board_cache ORDER BY board"),
        "llm": llm.provider(),
    }


@app.post("/api/refresh")
async def refresh():
    tid = _start_task(lambda progress: sources.refresh_boards(force=True))
    return {"task_id": tid}


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
