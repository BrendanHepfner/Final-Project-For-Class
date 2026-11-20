"""Find postings that repeat each other and point the repeats at one "canonical" posting.

Two open postings are duplicates when they have the same:
  - job title    (ignoring case, punctuation and spacing)
  - company      (normalized like Company.key, so "Stripe, Inc." == "Stripe")
  - location     where both list one: "Denver, CO" == "Denver, Colorado, United States";
                 multi-location postings match if they share a place
  - salary       where both list one: yearly min and max within 5%

A field that's blank on either posting is skipped ("where applicable"). So the same job
from Greenhouse and from Glassdoor collapses into one, and so does a company re-posting
the same opening. Postings for the same title in different cities stay separate.

The canonical posting is the most trustworthy copy: hand-added > company job board >
government > aggregators, then the one with pay listed, then the newest. The others get
JobPosting.duplicate_of = canonical, and search only shows duplicate_of IS NULL.

mark_duplicates() recomputes everything for open postings (~1 s for 20k); the fetcher
calls it after every refresh.
"""
import re
from collections import defaultdict

from django.db import transaction

from ..models import JobPosting, company_key

# Lower number = preferred as the copy we show.
SOURCE_RANK = {
    "manual": 0,
    "greenhouse": 1, "lever": 1, "ashby": 1, "workday": 1, "smartrecruiters": 1,
    "usajobs": 2,
    "jsearch": 3, "adzuna": 3, "glassdoor": 3, "remotive": 3, "github": 3,
}

US_STATES = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar", "california": "ca",
    "colorado": "co", "connecticut": "ct", "delaware": "de", "florida": "fl", "georgia": "ga",
    "hawaii": "hi", "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia",
    "kansas": "ks", "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn", "mississippi": "ms",
    "missouri": "mo", "montana": "mt", "nebraska": "ne", "nevada": "nv", "new hampshire": "nh",
    "new jersey": "nj", "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or", "pennsylvania": "pa",
    "rhode island": "ri", "south carolina": "sc", "south dakota": "sd", "tennessee": "tn",
    "texas": "tx", "utah": "ut", "vermont": "vt", "virginia": "va", "washington": "wa",
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy", "district of columbia": "dc",
}
COUNTRY_WORDS = {"united states", "united states of america", "usa", "us", "u s", "u s a"}
SALARY_TOLERANCE = 0.05


def norm_title(title):
    return " ".join(re.sub(r"[^a-z0-9+#]+", " ", (title or "").lower()).split())


def _clean(text):
    text = " ".join(re.sub(r"[^a-z0-9 ]+", " ", text).split())
    return "us" if text in COUNTRY_WORDS else text


def norm_place(place):
    """One location -> (place, region), with US state names turned into codes.

    "Denver, Colorado, United States" -> ("denver", "co")
    "Canada"                          -> ("canada", "")
    "Remote - US" / "Remote (USA)"    -> ("remote", "us");  "Remote" -> ("remote", "")
    """
    text = (place or "").lower()
    if "remote" in text:
        return ("remote", _clean(text.replace("remote", " ")))
    parts = [_clean(p) for p in text.split(",")]
    parts = [p for p in parts if p]
    if len(parts) > 1 and parts[-1] == "us":
        parts = parts[:-1]  # "Denver, CO, United States" -> "Denver, CO"
    if not parts:
        return None
    state = parts[1] if len(parts) > 1 else ""
    return (parts[0], US_STATES.get(state, state))


def norm_locations(location):
    """All places in a location string ("A; B", "A / B", "A | B")."""
    places = set()
    for piece in re.split(r";|\s/\s|\|", location or ""):
        place = norm_place(piece)
        if place:
            places.add(place)
    return places


def same_place(a, b):
    """Cities equal, and states equal unless one of them doesn't say."""
    return a[0] == b[0] and (a[1] == b[1] or not a[1] or not b[1])


def locations_match(a, b):
    if not a or not b:
        return True  # one posting doesn't list a location: not applicable
    return any(same_place(x, y) for x in a for y in b)


def _close(x, y):
    return abs(x - y) <= SALARY_TOLERANCE * max(x, y)


def salaries_match(a, b):
    """a, b = (salary_min, salary_max). Skipped when either posting lists no pay."""
    a_lo, a_hi = a[0] or a[1], a[1] or a[0]
    b_lo, b_hi = b[0] or b[1], b[1] or b[0]
    if not a_lo or not b_lo:
        return True
    return _close(a_lo, b_lo) and _close(a_hi, b_hi)


def is_duplicate(a, b):
    """a, b are the row dicts built in mark_duplicates (same title + company already)."""
    return locations_match(a["places"], b["places"]) and salaries_match(a["pay"], b["pay"])


def _preference(row):
    has_pay = bool(row["pay"][0] or row["pay"][1])
    newest = -(row["date_posted"].toordinal() if row["date_posted"] else 0)
    return (SOURCE_RANK.get(row["source"], 9), not has_pay, newest, row["id"])


def find_duplicates(rows):
    """{duplicate_id: canonical_id} for a list of row dicts (see mark_duplicates)."""
    groups = defaultdict(list)
    for row in rows:
        if row["title"] and row["company"]:
            groups[(row["title"], row["company"])].append(row)

    result = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        canonicals = []
        for row in sorted(group, key=_preference):
            match = next((c for c in canonicals if is_duplicate(row, c)), None)
            if match is None:
                canonicals.append(row)
            else:
                result[row["id"]] = match["id"]
    return result


def mark_duplicates():
    """Recompute JobPosting.duplicate_of for every open posting. Returns the number of
    postings currently hidden as duplicates."""
    rows = []
    current = {}
    fields = ("id", "title", "company", "location", "salary_min", "salary_max",
              "source", "date_posted", "duplicate_of_id")
    for r in JobPosting.objects.filter(is_active=True).values_list(*fields).iterator(chunk_size=2000):
        pk, title, company, location, lo, hi, source, posted, dup = r
        current[pk] = dup
        rows.append({
            "id": pk, "title": norm_title(title), "company": company_key(company),
            "places": norm_locations(location), "pay": (lo, hi),
            "source": source, "date_posted": posted,
        })

    wanted = find_duplicates(rows)

    by_canonical = defaultdict(list)
    for pk, canonical in wanted.items():
        if current.get(pk) != canonical:
            by_canonical[canonical].append(pk)
    freed = [pk for pk, dup in current.items() if dup is not None and pk not in wanted]

    with transaction.atomic():
        for canonical, pks in by_canonical.items():
            JobPosting.objects.filter(pk__in=pks).update(duplicate_of=canonical)
        for start in range(0, len(freed), 500):
            JobPosting.objects.filter(pk__in=freed[start:start + 500]).update(duplicate_of=None)
        # Closed postings never count as duplicates (or hide anything).
        JobPosting.objects.filter(is_active=False, duplicate_of__isnull=False).update(duplicate_of=None)
    return len(wanted)
