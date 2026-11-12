# JobFinder

A local job search tool for students. It pulls postings from public job-board APIs, ranks them by how
well they fit your resume, and has copy buttons for filling out applications. Everything runs on your
computer: your resumes, keys, and data stay in the `data/` folder.

## Run it

**Windows:** double-click `run.bat`.
**macOS/Linux:** run `./run.sh`.

The first run creates a Python environment and installs dependencies (needs Python 3.10+). After that,
the app opens at http://localhost:8765. The first search takes about 30 seconds while it downloads
every company's job board; searches after that are fast.

## Using it

1. **Resumes:** upload a PDF/DOCX/TXT. You can keep several (e.g. "SWE", "Controls", "Sales") and
   pick one per search. Check the parsed profile and fix anything it got wrong.
2. **Search:** job title keywords are the only required field. Comma-separate alternatives:
   `autonomy engineer, robotics engineer, software intern`. Location accepts cities, states
   (`CA`, `Texas`), metros (`Bay Area`, `DC`, `LA`, `Seattle`, `Boston`), `Remote`, or `US`.
3. **Results** are ranked by a blend of resume fit (60%), keyword match (30%), and salary (10%).
   You can change the weights in Settings. Postings missing salary, years of experience, or level are
   kept and labeled. Security clearance requirements are flagged in red.
4. **Apply:** "Open & apply" opens the posting and marks it applied in the Tracker. The **Apply Kit**
   tab has copy buttons for your contact info, each job and bullet, education, skills, saved answers
   (work authorization, relocation...), and a resume download.
5. **Alerts:** "Save as alert" re-runs a search on a schedule and shows only new postings.

## AI (optional)

In **Settings**, choose Claude or ChatGPT and paste your own API key
([Anthropic](https://console.anthropic.com/), [OpenAI](https://platform.openai.com/api-keys)).
With a key, the app:
- parses resumes accurately,
- gives the top 30 results (adjustable) a 0-100 fit score with a short explanation and missing skills,
- drafts cover letters.

Fit scores are cached, so repeat searches don't cost anything extra. The Claude default is
`claude-opus-5-5` and the OpenAI default is `gpt-5`; both can be changed in Settings. For lower cost,
use `claude-haiku-5-5` or a smaller OpenAI model.

**No API key?** Everything still works using built-in keyword and skill matching. You can also click
**Export for any LLM** on the search page, which creates a folder containing your resume, the postings,
and a ready-made `PROMPT.md`. Drop those files into ChatGPT, Claude.ai, or Gemini to get a ranking.
The Resumes tab has the same kind of export for parsing a resume.

## Where the jobs come from

- **Company boards (no setup):** ~90 companies' official Greenhouse, Lever, and Ashby job feeds,
  weighted toward defense/autonomy (Anduril, Shield AI, Saronic, Epirus, Chaos, Mach, Skydio, Vannevar,
  Palantir, SpaceX...), plus robotics, AI, software, fintech, and sales-tech companies. To add one,
  find its board URL (`boards.greenhouse.io/<slug>`, `jobs.lever.co/<slug>`, or
  `jobs.ashbyhq.com/<slug>`) and add a line to `app/companies.json`.
- **Remotive** (no setup): remote jobs.
- **Optional free keys** (in Settings) for broader coverage:
  - [Adzuna](https://developer.adzuna.com/): a large general job aggregator.
  - [USAJobs](https://developer.usajobs.gov/apirequest/): federal and DoD civilian jobs.
  - [JSearch](https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch): Google for Jobs, which covers
    LinkedIn/Indeed/Glassdoor listings (free tier is about 200 requests/month).

The app doesn't scrape LinkedIn, Indeed, or Handshake directly. Their terms forbid it and they block bots.

## Alerts when the app is closed

Saved searches run in the background while the app is open. To also check when it's closed, use
Windows Task Scheduler: create a basic task, set it to run daily, and use **Start a program** →
`run_alerts.bat` from this folder. To get emails, fill in the SMTP fields in Settings (for Gmail, use
an [app password](https://myaccount.google.com/apppasswords)).

## Sharing with classmates

Share the folder **without** `data/`, which holds your resumes and API keys. Each person runs their own copy
and uses their own key.

## Project layout

```
app/main.py        API routes
app/search.py      filtering + ranking pipeline
app/sources.py     job board / aggregator clients
app/enrich.py      salary / YOE / degree / level extraction
app/resume.py      resume text extraction + parsing
app/llm.py         Claude / OpenAI wrapper
app/alerts.py      saved searches + alert loop
app/export.py      "bring your own LLM" export folders
static/            UI (plain HTML/CSS/JS)
data/              your database, resumes, exports (git-ignored)
```
