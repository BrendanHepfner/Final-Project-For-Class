# Job data: where it comes from, how it's stored, how to use it

The app fills its database with real job postings from public job-board APIs. This
guide covers what's stored, how it gets there, and how to read it in your own code.

**Short version:** every job is a row in `jobfinder.JobPosting`. Query it with the
Django ORM like any other model. To get what search shows, filter on `is_active=True`
and `duplicate_of__isnull=True` (this skips repeats of the same job; see "Duplicates" below):

```python
from jobfinder.models import JobPosting

JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True, title__icontains="intern")
```

---

## 1. Getting data on your machine

`db.sqlite3` is git-ignored, so every teammate has their own database. After you
pull these changes:

```bash
pip install -r requirements.txt     # requests, pdfplumber, python-docx, numpy, model2vec
python manage.py migrate            # new tables/columns (jobfinder 0004-0008, documents 0001)
python manage.py refresh_jobs       # downloads ~85,000 postings, marks duplicates, indexes them for resume matching
```

The first `refresh_jobs` also downloads the semantic matching model (30 MB, into `models/`,
git-ignored). See §7, "Semantic matching".

The first `refresh_jobs` takes about 5–6 minutes (88 company boards + four GitHub lists, then
about 3 minutes indexing every posting for resume matching). Later runs skip anything that
hasn't changed and take about a minute.

If you skip that step, it still works: the first visit to `/search/` starts the download
in the background, and the page says "Pulling the latest postings..." until it finishes.

---

## 2. Where postings come from

| Source | What it is | Key needed? | When it's fetched |
|---|---|---|---|
| **Greenhouse**, **Lever**, **Ashby** | Official public job-board APIs for the 88 companies in `jobfinder/scraper/companies.json` (Stripe, SpaceX, Anduril, OpenAI...) | No | Each board is re-downloaded at most every 6 hours |
| **Workday**, **SmartRecruiters** | Public job-board APIs for companies that users add on their profile page (see §5) | No | Same as above. These list APIs have no descriptions, so the postings are searchable by title, company and location only |
| **Remotive** | Remote-only jobs | No | Every 6 hours, along with the boards |
| **GitHub job lists** | Community-kept internship and new-grad lists: [SimplifyJobs/Summer2027-Internships](https://github.com/SimplifyJobs/Summer2027-Internships), [SimplifyJobs/New-Grad-Positions](https://github.com/SimplifyJobs/New-Grad-Positions), [vanshb03/Summer2027-Internships](https://github.com/vanshb03/Summer2027-Internships), [vanshb03/New-Grad-2027](https://github.com/vanshb03/New-Grad-2027). About 11k open listings, mostly software/data/hardware, updated daily | No | Every 6 hours, along with the boards. Each repo's `.github/scripts/listings.json` is downloaded whole. No descriptions (title, company, locations, link, date, degrees, sponsorship only) |
| **Adzuna**, **USAJOBS**, **JSearch** | Job search APIs, queried with the user's search keywords | Yes (free) | Live, when someone searches. The same keywords are cached for 6 hours |
| **Glassdoor** (via [omkarcloud/glassdoor-scraper](https://github.com/omkarcloud/glassdoor-scraper)) | Extra postings, plus **company ratings** | Self-hosted server, or a RapidAPI key | Postings: live, like Adzuna. Ratings: only for companies on a search results page, cached 30 days |

GitHub itself shut down its own job board (GitHub Jobs) in 2021, so "GitHub postings" means
these community lists, which are where a lot of student software jobs get shared. Internship
lists are tagged `experience_level="intern"`, new-grad lists `"entry"`; the term ("Summer 2027")
and visa sponsorship are in `raw_data["terms"]` / `raw_data["sponsorship"]`. The repos are renamed
each year (Summer2027 → Summer2028): GitHub redirects the old names, but update `GITHUB_LISTS`
when that happens. External ids use the listing's UUID, so a rename doesn't create new rows.

Everything except Glassdoor is an official public API or a public data file meant for this kind of use. Glassdoor
has no public API. The glassdoor-scraper project reads Glassdoor's website, which Glassdoor's
terms of use don't allow. It's off unless someone sets it up (see §5).

### How a search works

```
User hits /search/?q=data+analyst&location=Denver
   │
   ├─ 1. Are company boards older than 6 h?  ──yes──►  start background process:
   │                                                      download boards + Remotive + GitHub lists
   │                                                      → save to JobPosting
   ├─ 2. Keyed APIs configured (API key env vars set)?
   │        ──yes──►  start background thread: ask Adzuna/USAJOBS/JSearch/Glassdoor for
   │                  "data analyst" → save to JobPosting (skipped if cached)
   ├─ 3. Query JobPosting (is_active, keywords, filters) → paginate (25 per page)
   ├─ 4. Glassdoor configured?  ──yes──►  for companies on THIS page with no rating
   │                                      (or one older than 30 days): start background
   │                                      thread: look it up, save it on the Company row (*)
   ├─ 5. Render now, with the ratings already saved
   └─ 6. Browser (static/js/live-updates.js) asks /search/updates/ until the threads finish:
         adds the new ratings, and a "Show them" link if new postings were saved
   (*) Steps 2 and 4 really start at the first /search/updates/ request, so a page that is only
       loaded ahead of time (static/js/prefetch.js) costs no API calls.
```

The search page itself only reads the database. The fetcher writes new rows into the
same table, so new postings show up in ordinary queries.

### Code layout

```
jobfinder/
├── models.py                    JobPosting, CompanyBoard, JobFetchLog, Application
├── views.py                     search_jobs() calls the fetcher, then queries the DB
├── admin.py                     admin screens for all four models
├── management/commands/
│   └── refresh_jobs.py          `python manage.py refresh_jobs`
└── scraper/
    ├── __init__.py              public functions (import from here)
    ├── companies.json           starter list of company boards
    ├── conf.py                  default settings
    ├── sources.py               HTTP calls + turn each API's JSON into a standard dict
    ├── glassdoor.py             client for the glassdoor-scraper API (jobs, company ratings)
    ├── sites.py                 find the job board behind a careers URL (profile page)
    ├── enrich.py                regexes that guess salary, years, degree, level...
    ├── store.py                 save standard dicts as JobPosting + Company rows
    ├── worker.py                runs the full refresh as its own process
    ├── background.py            runs outside lookups on threads so pages don't wait
    └── refresh.py               orchestration: which sources, when, background threads
```

---

## 3. How the data is stored

`Application` (saved jobs) is unchanged and still points at `JobPosting`.

```
                 Company 1 ──┐
                             │ (employer)
CompanyBoard 1 ──────────── * JobPosting 1 ──── * Application * ──── 1 CustomUser
     1                                                                    1 │ 1
     └──── * UserCompanySite * ──────────────────────────────────────────────┘
                (careers sites a user added)
JobFetchLog    (stands alone: one row per API call)
```

### `JobPosting` (table `jobfinder_jobposting`): one row per job

Fields that already existed:

| Field | Type | Notes |
|---|---|---|
| `id` | int | Primary key. Use this in URLs (`/jobs/<id>/`) |
| `title`, `company`, `location` | text | `location` may list several places joined with `; ` |
| `job_type` | choice | `full_time`, `part_time`, `internship`, `contract` |
| `work_arrangement` | choice | `on_site`, `remote`, `hybrid` |
| `description` | text | Plain text (HTML already stripped) |
| `apply_url` | URL | Link to the real application page |
| `date_posted` | date / null | |
| `expires_at` | date / null | Application deadline when the source gives one. Null means no known deadline |
| `external_id` | text, unique / null | `"<source>:<board>:<id>"`, e.g. `greenhouse:stripe:7012345`. **Null means the posting was added by hand** |
| `is_active` | bool | **False = closed** (no longer on its board). Hidden from search but kept so saved jobs don't break |

Fields added by the fetcher (migration `0004_job_fetching`):

| Field | Type | Notes |
|---|---|---|
| `source` | choice | `manual`, `greenhouse`, `lever`, `ashby`, `workday`, `smartrecruiters`, `remotive`, `github`, `adzuna`, `usajobs`, `jsearch`, `glassdoor` |
| `board` | FK → CompanyBoard / null | Set for company-board postings |
| `employer` | FK → Company / null | The company behind the posting, with its rating and details. Matched on the normalized company name |
| `duplicate_of` | FK → JobPosting / null | Set when this posting repeats another one (the "canonical" copy). **Search only shows rows where this is null.** Reverse: `job.duplicates.all()` lists the other copies. Recomputed after every refresh, so don't set it by hand |
| `raw_data` | JSON | **The source's whole original record** (long description HTML removed, since that's already in `description`). Fields without a column of their own end up here: Greenhouse `metadata`/`departments`, Lever `team`, Ashby `department`, Glassdoor `is_easy_apply`, `salary.median`... |
| `industry` | text | From `companies.json` (e.g. "Defense & Autonomy", "Fintech") or the API's category |
| `salary_min`, `salary_max` | int / null | **Yearly USD.** Hourly pay is ×2080. Null = not listed |
| `salary_text` | text | Pay as the posting words it, e.g. `"$120,000 – $150,000 USD"` |
| `experience_level` | choice | `intern`, `entry`, `mid`, `senior` (guessed from the title and years asked for) |
| `min_years_experience` | int / null | Smallest "N+ years" in the description |
| `degree` | choice | `associate`, `bachelor`, `master`, `phd`, or blank |
| `degree_required` | bool | True if the degree reads as required rather than "preferred" |
| `clearance` | text | The phrase that mentions a security clearance (e.g. `"TS/SCI"`), blank if none |
| `skills` | JSON list / null | Skills from the shared vocabulary in the title + description, e.g. `["python", "sql"]`. Compare with `Resume.skills` (§7). `null` = not indexed yet |
| `match_terms` | binary / null | Packed stem counts of the title + description, for the match score's TF-IDF. Internal: use `jobfinder.matching` rather than reading it |
| `first_seen` / `last_seen` | datetime | When the fetcher first and most recently saw it |

Handy property: `job.salary_display` returns pay as one string, or `""`.

> **Fields the fetcher guessed** (`experience_level`, `min_years_experience`, `degree`,
> `clearance`, and salary when the API didn't provide it) come from regexes in
> `scraper/enrich.py`. They're usually right but not always. Label them as estimates in the UI.

### `Company`: one row per employer

Created automatically for every company name a posting mentions. Normalization makes
"Stripe", "Stripe, Inc." and "stripe" the same row (`company_key()` in `models.py`).

| Field | Notes |
|---|---|
| `key`, `name` | Normalized name (unique) and display name |
| `website`, `logo_url`, `description`, `industry`, `sector`, `size`, `revenue`, `company_type`, `headquarters`, `founded_year`, `ceo_name` | Filled in by whichever source knows them. Glassdoor knows the most |
| `rating` | **Glassdoor overall rating, out of 5** (one decimal). Null = not looked up yet, or not on Glassdoor |
| `rating_career_opportunities`, `rating_compensation_benefits`, `rating_culture_values`, `rating_diversity_inclusion`, `rating_senior_management`, `rating_work_life_balance` | Glassdoor category ratings, out of 5 |
| `ceo_approval_rate`, `recommend_to_friend_rate` | Percent, 0–100 |
| `reviews_count` | Number of Glassdoor reviews |
| `glassdoor_id`, `glassdoor_url` | If a name matched the wrong company, fix `glassdoor_id` in admin and run "Look up Glassdoor ratings now" |
| `glassdoor_checked_at`, `glassdoor_error` | When we last asked Glassdoor, and why it failed (e.g. "Not found on Glassdoor") |
| `glassdoor_data` | **Glassdoor's whole company record** (awards, competitors, benefits counts, rating benchmarks...) |

Handy property: `company.sub_ratings` returns `[("Work/life balance", 3.9), ...]` for the ratings that are set.

Ratings are **only looked up for companies on a search results page** (at most 25 per page),
never for the whole table. After that the row acts as a cache: no new lookup for 30 days.

### `CompanyBoard`: the company boards we download

| Field | Notes |
|---|---|
| `name`, `industry` | Shown on postings |
| `ats` | `greenhouse`, `lever`, `ashby`, `workday`, or `smartrecruiters` |
| `slug` | The company's ID on that system, e.g. `stripe` → `boards-api.greenhouse.io/v1/boards/stripe/jobs`. Workday: `"<tenant>/<site>"` |
| `host` | Workday only, e.g. `nvidia.wd5.myworkdayjobs.com` |
| `careers_url` | The page a user typed in, if a user added the board. Blank for boards from `companies.json` |
| `is_active` | Uncheck to stop downloading this company |
| `last_fetched`, `last_error`, `job_count` | Result of the latest download attempt |

### `UserCompanySite`: careers sites users added

`user`, `board`, `url`, `added_at`. The board is shared, so its jobs appear in **everyone's**
search. When the last user removes a user-added board, it's switched off and its postings are hidden.

### `JobFetchLog`: one row per API call

`source`, `query`, `location`, `fetched_at`, `job_count`, `error`. It's used to cache
keyword searches, and it's the first place to look when a source seems to return nothing.

---

## 4. Accessing the data

### 4a. In Python (views, scripts, `python manage.py shell`)

**Always start from open postings.** Closed and expired postings stay in the table:

```python
from django.db.models import Q
from django.utils import timezone
from jobfinder.models import JobPosting

today = timezone.localdate()
open_jobs = JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True).filter(
    Q(expires_at__isnull=True) | Q(expires_at__gte=today)
)
```

Common queries:

```python
# Internships in Colorado
open_jobs.filter(job_type="internship", location__icontains="CO")

# Remote entry-level jobs paying at least $80k a year
open_jobs.filter(work_arrangement="remote", experience_level="entry", salary_min__gte=80_000)

# Jobs at one company, newest first
open_jobs.filter(company__iexact="SpaceX").order_by("-date_posted")

# Everything from one board (via the foreign key)
from jobfinder.models import CompanyBoard
CompanyBoard.objects.get(slug="stripe").postings.filter(is_active=True)

# No clearance, bachelor's or less
open_jobs.filter(clearance="").exclude(degree__in=["master", "phd"])

# Posted in the last week
from datetime import timedelta
open_jobs.filter(date_posted__gte=today - timedelta(days=7))

# Count by industry
from django.db.models import Count
open_jobs.values("industry").annotate(n=Count("id")).order_by("-n")

# One posting
job = JobPosting.objects.get(pk=123)
job.title, job.company, job.salary_display, job.get_experience_level_display()

# Company info and rating (use select_related to avoid one query per posting)
jobs = open_jobs.select_related("employer")
for job in jobs[:10]:
    print(job.title, job.employer.name, job.employer.rating)

# Jobs at companies rated 4+ on Glassdoor, best rated first
open_jobs.filter(employer__rating__gte=4).order_by("-employer__rating")

# A company and all its open jobs
from jobfinder.models import Company
stripe = Company.objects.get(key="stripe")
stripe.rating, stripe.sub_ratings, stripe.size, stripe.headquarters
stripe.postings.filter(is_active=True)

# Anything the source sent that has no column: raw_data (JSON)
job.raw_data.get("departments")                   # Greenhouse
open_jobs.filter(source="glassdoor", raw_data__is_easy_apply=True)   # JSON lookups work too
stripe.glassdoor_data.get("competitors")          # Glassdoor's full company record
```

Ratings only exist for companies that have appeared on a search page while Glassdoor
was configured, so expect `employer.rating` to be `None` for many rows.

Use the choice constants instead of raw strings if you prefer:
`JobPosting.JobType.INTERNSHIP`, `JobPosting.WorkArrangement.REMOTE`,
`JobPosting.ExperienceLevel.ENTRY`, `JobPosting.Source.GREENHOUSE`.

A user's saved jobs (the existing tracker) still go through `Application`:

```python
request.user.applications.select_related("job")      # Application rows
JobPosting.objects.filter(applications__user=request.user)  # the postings themselves
```

### 4b. In templates

```django
{{ job.title }} at {{ job.company }}
{{ job.get_job_type_display }}            {# "Internship" #}
{{ job.get_work_arrangement_display }}    {# "Remote" #}
{{ job.get_experience_level_display }}    {# "Entry level" #}
{{ job.salary_display|default:"Not listed" }}
{% if job.clearance %}Requires clearance{% endif %}
{% if job.employer.rating %}★ {{ job.employer.rating }} / 5{% endif %}
{% for label, value in job.employer.sub_ratings %}{{ label }}: {{ value }}{% endfor %}
<a href="{{ job.apply_url }}" target="_blank" rel="noopener">Apply</a>
<a href="{{ job.get_absolute_url }}">Details</a>
```

### Duplicates

The same job often shows up more than once: on the company's own board and again on
Adzuna/JSearch/Glassdoor, or posted twice by the company. `jobfinder/scraper/dedupe.py`
groups open postings and treats two as duplicates when they have the same:

| Field | Compared as | When it's blank on either posting |
|---|---|---|
| Job title | case, punctuation and spacing ignored (`"Software Engineer, II"` = `"software engineer ii"`) | never a duplicate |
| Company | normalized like `Company.key` (`"Stripe, Inc."` = `"Stripe"`) | never a duplicate |
| Location | city + state, state names = codes, country dropped (`"Denver, CO"` = `"Denver, Colorado, United States"`). Multi-location postings match if they share a place. `"Remote - US"` ≠ `"Remote - Poland"` | skipped (still a duplicate) |
| Salary | yearly min and max each within 5% | skipped (still a duplicate) |

From each group, one copy is kept visible: hand-added > company board > USAJOBS > aggregators,
then the one that lists pay, then the newest. The others get `duplicate_of` pointing at it.
Same title in different cities, or with clearly different pay, stays separate.

`mark_duplicates()` recomputes everything (~1 s for 20k postings). It runs after every board
refresh, Remotive/GitHub refresh and keyword-API search, and from `refresh_jobs`. Run it yourself after
bulk changes:

```python
from jobfinder import scraper
scraper.mark_duplicates()            # returns how many postings are hidden

# Every copy of a job, including the hidden ones
job = JobPosting.objects.get(pk=123)
[job, *job.duplicates.all()]
JobPosting.objects.filter(is_active=True, duplicate_of__isnull=False).count()   # hidden copies
```

When a canonical posting closes, its copies come back on the next pass, so a job stays in
search as long as any copy is open. The job detail page lists the other copies under
"Also listed on".

### 4c. Django admin (`/admin/`)

Create an admin user with `python manage.py createsuperuser`, then:
- **Job postings**: browse, search, and filter by source, level, industry, active, and
  **duplicate of** ("Empty" = what search shows).
- **Company boards**: add a company, switch one off, or select boards and run
  **"Refresh selected boards now"**. `last_error` shows why a board failed.
- **Companies**: ratings and details. Select companies and run **"Look up Glassdoor ratings now"**
  to force a fresh lookup.
- **User company sites** / **Job search settings**: what users added, and which keys they set (values hidden).
- **Job fetch logs**: the history of API calls.

### 4d. Raw SQL / export

```bash
python manage.py dbshell              # needs the sqlite3 CLI
```
```sql
SELECT title, company, salary_min FROM jobfinder_jobposting
WHERE is_active = 1 AND duplicate_of_id IS NULL AND experience_level = 'entry' LIMIT 20;
```

Or open `db.sqlite3` in [DB Browser for SQLite](https://sqlitebrowser.org/).

```bash
python manage.py dumpdata jobfinder.JobPosting --indent 2 > jobs.json
```

---

## 5. Getting more data in

### Refresh from the command line

```bash
python manage.py refresh_jobs                    # stale boards + Remotive + GitHub lists
python manage.py refresh_jobs --force            # every board, even fresh ones
python manage.py refresh_jobs --board stripe     # one board (repeat --board for more)
python manage.py refresh_jobs --query "data analyst" --location Denver   # keyed APIs
```

### From code

```python
from jobfinder import scraper

scraper.refresh_all()                                  # boards + Remotive + GitHub lists
scraper.refresh_all(force=True)
scraper.refresh_boards(boards=[board1, board2])
scraper.search_keyword_sources("nurse", "Missoula")   # keyed APIs only (waits for them)
scraper.start_keyword_search("nurse", "Missoula")     # the same on a background thread
scraper.refresh_in_background_if_stale()               # what /search/ calls
```

### Add a company

**Easiest:** any logged-in user can paste a careers page (e.g. `careers.roblox.com`) under
**My Information → Company career sites**. `scraper/sites.py` works out which job board is
behind it, in this order:
1. the URL itself is a job-board link;
2. the page's HTML links to one;
3. it guesses the company ID from the domain (`roblox`) and asks each board system whether it
   exists. A guess counts only if the board's name matches the domain, so `example.org`
   doesn't pick up Greenhouse's "example" demo board.

Greenhouse/Lever/Ashby boards download right away (about 1 second). Workday and
SmartRecruiters page 20–100 jobs per request, so they download in the background (up
to about a minute for 1,000 jobs, the `MAX_JOBS_PER_BOARD` cap). Sites built on any
other system get a "not supported" message.

In code: `scraper.add_company_site(user, url)` / `scraper.remove_company_site(site)`.

**For the team's permanent list:** use **Admin → Company boards → Add**, or add the company to
`jobfinder/scraper/companies.json` (new entries are picked up on the next `refresh_jobs`).
To find the slug, open the company's careers page and look at the job-board link:

| Link looks like | ats | slug |
|---|---|---|
| `boards.greenhouse.io/discord` or `job-boards.greenhouse.io/discord` | `greenhouse` | `discord` |
| `jobs.lever.co/palantir` | `lever` | `palantir` |
| `jobs.ashbyhq.com/openai` | `ashby` | `openai` |
| `nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite` | `workday` | `nvidia/NVIDIAExternalCareerSite` (+ `host`) |
| `careers.smartrecruiters.com/BoschGroup` | `smartrecruiters` | `BoschGroup` |

### Turn on the keyed APIs (optional)

Each source is skipped until it has keys. Set them as environment variables, so they never
reach GitHub; `scraper.resolve_keys()` reads them for the code.

| Source | How to get a key | Env variables |
|---|---|---|
| Adzuna | Sign up at https://developer.adzuna.com/signup. The **App ID** and **App Key** are on the dashboard | `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |
| USAJOBS | Fill in the form at https://developer.usajobs.gov/apirequest/. The key arrives by email. The email address is part of every request (the API requires it) | `USAJOBS_API_KEY`, `USAJOBS_EMAIL` |
| JSearch | Create a free https://rapidapi.com account, open https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch, subscribe to the free **Basic** plan, and copy `X-RapidAPI-Key` | `JSEARCH_API_KEY` |
| Glassdoor (hosted) | Same RapidAPI account: subscribe to https://rapidapi.com/OmkarCloud/api/best-glassdoor-scraper-free-1000-calls (free: 1,000 calls/month). One RapidAPI key covers both | `GLASSDOOR_RAPIDAPI_KEY` |
| Glassdoor (self-hosted, no key) | `git clone https://github.com/omkarcloud/glassdoor-scraper`, `pip install -r requirements.txt`, `python run.py` (serves on port 8000) | `GLASSDOOR_API_URL=http://localhost:8000` |

PowerShell (current window only): `$env:ADZUNA_APP_ID="..."; $env:ADZUNA_APP_KEY="..."`,
then `python manage.py runserver`.

**Glassdoor costs:** each company costs 2 calls (find the company, then its details).
A results page has at most 25 companies, and each company is looked up once per 30 days.
Run the self-hosted copy in a separate folder, not inside this repo.

### Add hand-made postings

Add them in admin as before. Leave `external_id` blank and `source` = "Added by hand".
The fetcher never touches rows without an `external_id`.

---

## 6. Rules and gotchas

1. **Filter on `is_active=True` and `duplicate_of__isnull=True`** whenever you list postings
   for students. Closed postings are kept, never deleted, so saved jobs in the tracker don't
   vanish. Duplicates stay in the table too (a saved job may be one), just hidden from lists.
2. **Don't hand-edit fetched postings.** The next refresh overwrites fetched fields. To hide
   one company, switch off its `CompanyBoard`.
3. **Salary is yearly USD.** Compare `salary_min`/`salary_max` as numbers; show `salary_display`.
4. **Use `external_id` to identify a job across refreshes.** `id` stays the same too, but
   only within your own database. Teammates' databases have different ids.
5. **Search keywords with `fulltext.keyword_filters(q)`** (`jobfinder/fulltext.py`), not
   `description__icontains`, which reads about 140 MB of text. It uses an SQLite full-text index
   (`jobfinder_fts`) that triggers keep in sync. A word matches words that start with it: "sql"
   finds "SQLite" but not "MySQL". Job lists should also skip the long columns, as
   `views._cards()` does.
6. **Tests must not hit the network.** Use
   `@override_settings(JOB_FETCH={"AUTO_REFRESH": False, "ENABLE_REMOTIVE": False, "GITHUB_LISTS": []})` and
   mock `jobfinder.scraper.sources.fetch_board` (see `jobfinder/tests.py` for examples).
7. **Pages never wait for outside APIs** (`scraper/background.py`). A new company's rating or
   a new search's postings show up a few seconds after the page does. A source that fails is
   left alone for 5 minutes. In tests, mock `background._spawn`.
   The database runs in WAL mode (settings.sqlite_init_command): `db.sqlite3-wal` and `-shm` belong
   to it. Stop the app before copying `db.sqlite3`, or copy all three.
8. **Remotive** asks API users to credit them and to call no more than a few times a day.
   We fetch it every 6 hours and show "Source: Remotive" on each posting.

### Settings (`JOB_FETCH` in `django_project/settings.py`)

| Key | Default | Meaning |
|---|---|---|
| `AUTO_REFRESH` | `True` | `/search/` starts a background refresh when data is stale |
| `BOARD_CACHE_HOURS` | `6` | How old a board's data can get before it's re-downloaded |
| `QUERY_CACHE_HOURS` | `6` | How long a keyword search on a keyed API is reused |
| `KEYWORD_RESULT_DAYS` | `7` | Keyed-API postings not seen for this long are marked inactive |
| `ENABLE_REMOTIVE` | `True` | Include Remotive |
| `GITHUB_LISTS` | four repos (see §2) | GitHub job-list repos (`owner/name`) to download. `[]` turns them off |
| `GITHUB_MAX_AGE_DAYS` | `180` | Skip GitHub listings posted longer ago than this |
| `MAX_WORKERS` | `8` | Boards downloaded in parallel |
| `TIMEOUT` / `SEARCH_TIMEOUT` | `45` / `15` | Seconds per HTTP request (background / while a user waits) |
| `MAX_JOBS_PER_BOARD` | `1000` | Cap for paged boards (Workday, SmartRecruiters) |
| `RATING_CACHE_DAYS` | `30` | How long a company's Glassdoor rating is reused |
| `RATINGS_PER_SEARCH` | `25` | Most companies looked up on Glassdoor per results page |
| `GLASSDOOR_API_URL` / `GLASSDOOR_RAPIDAPI_KEY` | blank | Glassdoor, self-hosted or via RapidAPI |
| `WEIGHT_RESUME` / `WEIGHT_KEYWORD` / `WEIGHT_SALARY` | `0.6` / `0.3` / `0.1` | Match score weights (§7) |
| `SEMANTIC_MATCHING` | `True` | Meaning-based matching with vectors (§7). `False` = the prototype's TF-IDF scores, and no related postings |
| `SEMANTIC_MODEL` | `"minishlab/potion-base-8M"` | The model2vec model `refresh_jobs` downloads |

Defaults live in `jobfinder/scraper/conf.py`.

---

## 7. Resumes and match scores

Users upload resumes on `/documents/resume/upload/` (linked from `/profile/`). Each resume is
parsed into a profile and stored **in the same shape as the job data**, so the two compare
directly. Search then gives every result a **match score** (0–100), using the same formula as
the prototype (`app/search.py`, now only in git history).

### `documents.Resume` (table `documents_resume`): one row per uploaded resume

| Field | Type | Notes |
|---|---|---|
| `user` | FK → user | Reverse: `user.resumes.all()` |
| `name`, `filename`, `file` | text / file | The file lives under `media/resumes/<user id>/` (git-ignored). Only its owner can download it, via `/documents/resume/<pk>/file/` |
| `is_primary` | bool | The one search scores against (one per user). `documents.services.primary_resume(user)` |
| `raw_text` | text | Text extracted from the PDF (pdfplumber), DOCX (python-docx) or TXT |
| `profile` | JSON | The parsed resume: `name, email, phone, location, linkedin, github, website, summary, skills[], education[{school, degree, field, start, end, gpa}], experience[{title, company, location, start, end, bullets[]}], projects[{name, description, tech[]}], certifications[], total_yoe, skills_removed[]`. `skills_removed` holds lowercase skills the user clicked off (see below) |
| `edited` | bool | The user corrected skills / years on the resume page, or clicked a skill chip |
| `skills` | JSON list | Lowercase, same vocabulary as `JobPosting.skills` (plus whatever else the profile lists), minus `skills_removed` |
| `total_yoe` | float | Years of experience. Compare with `JobPosting.min_years_experience` |
| `degree` | choice | Highest degree, same values as `JobPosting.degree` |
| `match_terms` | binary | Packed stem counts, same format as `JobPosting.match_terms` |

The comparable columns (`skills`, `total_yoe`, `degree`, `match_terms`) are rebuilt whenever the
profile changes. Uploading a resume also fills in any *empty* fields on the user (name, phone,
school, skills...) and points `user.resume` / `user.resume_text` at the primary resume.

### How the score works (`jobfinder/matching/score.py`)

```
score = 0.6 × resume fit + 0.3 × keywords + 0.1 × salary
        (+8 for intern/entry postings, −5 for "level unclear", when the level filter is intern/entry only)

resume fit = 60 × similarity (resume vs. posting text) ÷ the best similarity in the results
           + 40 × share of the posting's skills the resume has (PyTorch implies machine learning, ...)
           − up to 25 when the posting wants more years than the resume shows (+1 year grace)
           capped at 45 when the posting has (almost) no description
keywords   = 100 × how well the title matches the search box (no search text: weight dropped)
salary     = pay percentile among the results that list pay (35 if not listed)
```

The similarity is semantic (next section) when the model is there, else the prototype's TF-IDF.
It is relative to the other results, like the prototype, so the same posting can
score differently in different searches. Word rarity (the IDF) is measured over every open
posting. The prototype measured it over the results only, so in a filtered search scores can
differ from it, usually by a point or two. `documents/tests.py` checks the numbers
against a copy of the prototype's code.

### Semantic matching (`jobfinder/matching/semantic.py`)

TF-IDF only counts shared words, so a nursing resume that mentions Epic (the charting software)
matched "Senior Language Programmer @ Epic Games". Semantic matching turns each posting and resume
into a vector of 256 numbers with a small model ([model2vec](https://github.com/MinishLab/model2vec)'s
`potion-base-8M`, 30 MB, numpy only, no PyTorch): texts about the same kind of work get similar
vectors even with different words. Turning all ~80k postings into vectors takes under a second.

- **Resume fit:** the TF-IDF part of the score is replaced by how much closer in meaning the posting
  is to the resume than the 90th-percentile posting (`TYPICAL_PERCENTILE`): only postings among the
  closest 10% get these points. Skills, years, salary and keywords are scored as before.
- **Related postings:** a keyword search with fewer than 10 results (`views.RELATED_BELOW`) also lists
  up to 10 postings close in meaning to the search ("teach kids" → "Elementary School Teacher"),
  under "Related postings". They pass the same filters. Cutoff: similarity ≥ 0.5
  (`matching.RELATED_MIN_SIMILARITY`; real searches score 0.55–0.75, gibberish under 0.45).
- **Where it lives:** `refresh_jobs` downloads the model to `models/` next to the database. The match
  index stores a vector per posting (in `match_index.npz`). Pages never download anything.
- **Fallback:** with model2vec not installed, the model not downloaded yet, or
  `JOB_FETCH["SEMANTIC_MATCHING"] = False`, everything works as before (TF-IDF, no related postings).
- **Tests** never load the real model (their database is in memory). `documents/tests.py` uses a
  `FakeModel` to test the semantic path; the prototype comparisons run without it.

```python
from jobfinder import matching
matching.related("teach kids", JobPosting.objects.filter(is_active=True))   # ids, closest first
matching.semantic.get_model()     # the model, or None when it's off/unavailable
```

### The match index (`jobfinder/matching/index.py`)

Scoring reads an in-memory index of every open posting instead of the database. It is saved as
`match_index.npz` next to the database (git-ignored, safe to delete: it is rebuilt), with the
semantic vectors when the model is there. Refreshes
and admin edits mark it out of date (`MatchIndexState`); then a background thread rebuilds it
while searches use the old one. If you change postings with `.update()` or `bulk_update()`,
call `matching.index.mark_changed()` afterward.

### Clicking skills to fix them

Under each search result (and on the job page), skills the resume has show with a check and
missing ones with an X. Clicking a check removes that skill; clicking an X adds it. The chips
POST to `/documents/resume/<pk>/skill/` (`skill`, `action=add|remove`) with `fetch()` and get
back the resume's full skill list, so every chip on the page updates at once
(`static/js/skill-chips.js`). Scores update when the page reloads ("Update scores").

- **Add:** the skill goes into `profile.skills`.
- **Remove:** the skill comes out of `profile.skills` and goes into `profile.skills_removed`.
  That keeps it out of `Resume.skills` even when the resume text mentions it, and out of
  `matching.resume_skills()` even when another skill implies it (PyTorch → machine learning).
- Adding it back, or typing it into the skills box on the resume page, takes it off
  `skills_removed`. The resume page also lists removed skills so they can be added back.
  "Parse again" starts over and clears them.
- In code: `documents.services.set_skill(resume, "rust", have=True)`.

Search sorts by **Best match** by default once the user has a resume.

### Using it in code

```python
from documents.services import primary_resume
from jobfinder import matching
from jobfinder.models import JobPosting

resume = primary_resume(request.user)            # None if they haven't uploaded one
ids = list(JobPosting.objects.filter(is_active=True, duplicate_of__isnull=True,
                                     title__icontains="intern").values_list("pk", flat=True))
fits = matching.score_results(ids, resume, query="intern")
best = sorted(ids, key=lambda pk: -fits.score(pk))[:10]
fits[best[0]]   # {"score", "resume_score", "keyword_score", "salary_score",
                #  "skills_matched", "skills_missing", "flags"}

# Simple comparisons straight from the columns:
job = JobPosting.objects.get(pk=best[0])
set(job.skills) - matching.resume_skills(resume)          # skills to add
job.min_years_experience, resume.total_yoe
```

### Gotchas

1. **Resumes are personal data.** `media/` is git-ignored; never commit it, and don't serve
   resume files from a public URL. Use the owner-only `resume_file` view.
2. **New postings need indexing** (`skills` / `match_terms`). Every refresh does it; postings
   not indexed yet are scored on the fly, so results are right, just slower.
3. **Tests:** override `JOB_FETCH` (as `documents/tests.py` does) so nothing is downloaded,
   and set `MEDIA_ROOT` to a temp folder.
