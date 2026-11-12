"""Saved searches + alerts. While the app is running, due searches re-run in the background;
new postings show up in the Alerts tab and (optionally) by email.

To get alerts when the app isn't open, schedule `run_alerts.bat` with Windows Task Scheduler
(or cron on macOS/Linux)."""
import asyncio
import json
import logging
import smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

from . import db
from .search import run_search

log = logging.getLogger("jobfinder.alerts")


_running: set[int] = set()


async def run_saved(search_id: int) -> list[dict]:
    if search_id in _running:
        raise ValueError("That search is already running; try again in a minute.")
    _running.add(search_id)
    try:
        return await _run_saved(search_id)
    finally:
        _running.discard(search_id)


async def _run_saved(search_id: int) -> list[dict]:
    s = db.row("SELECT * FROM searches WHERE id = ?", (search_id,))
    if not s:
        raise ValueError("Saved search not found")
    params = json.loads(s["params_json"])
    out = await run_search(params, s["resume_id"])
    known = {r["job_id"] for r in db.rows("SELECT job_id FROM search_hits WHERE search_id = ?", (search_id,))}
    first_run = not known and s["last_run"] is None
    # Alert only on postings that have never matched this search before *and* made the top N.
    # Everything else that matched is recorded silently, so jobs drifting into the top N don't re-alert.
    new = [] if first_run else [r for r in out["results"] if r["id"] not in known]
    new_ids = {r["id"] for r in new}
    scores = {r["id"]: r["score"] for r in out["results"]}
    stamp = db.now()
    with db.tx() as c:
        c.executemany(
            "INSERT OR IGNORE INTO search_hits(search_id, job_id, score, first_seen, seen) VALUES (?,?,?,?,?)",
            [(search_id, jid, scores.get(jid), stamp, 0 if jid in new_ids else 1)
             for jid in out["all_ids"] if jid not in known])
    db.execute("UPDATE searches SET last_run = ? WHERE id = ?", (db.now(), search_id))
    if new:
        _email(s["name"], new)
    return new


def due_searches() -> list[dict]:
    out = []
    now = datetime.now(timezone.utc)
    for s in db.rows("SELECT * FROM searches WHERE alert_enabled = 1"):
        if not s["last_run"]:
            out.append(s)
            continue
        last = datetime.fromisoformat(s["last_run"])
        if now - last >= timedelta(hours=float(s["interval_hours"] or 24)):
            out.append(s)
    return out


async def run_due() -> int:
    total = 0
    for s in due_searches():
        try:
            total += len(await run_saved(s["id"]))
        except Exception as e:
            log.warning("alert search %s failed: %s", s["id"], e)
    return total


async def loop():
    await asyncio.sleep(20)  # let the server finish starting
    while True:
        try:
            await run_due()
        except Exception as e:
            log.warning("alert loop error: %s", e)
        minutes = float(db.get_settings().get("alert_check_minutes") or 30)
        await asyncio.sleep(max(5, minutes) * 60)


def _email(search_name: str, jobs: list[dict]):
    s = db.get_settings()
    if not (s.get("smtp_host") and s.get("alert_email_to")):
        return
    msg = EmailMessage()
    msg["Subject"] = f"JobFinder: {len(jobs)} new match{'es' if len(jobs) != 1 else ''} for '{search_name}'"
    msg["From"] = s.get("smtp_user") or s["alert_email_to"]
    msg["To"] = s["alert_email_to"]
    lines = [f"{j['title']} - {j['company']} ({j['location']})\n  score {j['score']}  {j.get('salary_text') or ''}\n"
             f"  {j['url']}" for j in jobs]
    msg.set_content("New postings matching your saved search:\n\n" + "\n\n".join(lines))
    try:
        with smtplib.SMTP(s["smtp_host"], int(s.get("smtp_port") or 587), timeout=30) as smtp:
            smtp.starttls()
            if s.get("smtp_user"):
                smtp.login(s["smtp_user"], s.get("smtp_password", ""))
            smtp.send_message(msg)
    except Exception as e:
        log.warning("alert email failed: %s", e)
