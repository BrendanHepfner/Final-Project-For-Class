"""Nearby jobs first: the user's default location in search (accounts.CustomUser).

A user saves a home location ("Missoula, MT") and how much it counts (location_weight).
Search then ranks each posting by how near it is:

    2  in the user's city          ("Missoula, MT", "Missoula, Montana, United States")
    1  elsewhere in the user's state ("Helena, MT", "Bozeman, Montana")
    0  anywhere else

and moves nearby postings up the results by the weight:

    high    every city posting first, then every state posting, then the rest
    medium  up 50 places in the list, or +15 match points when sorting by best match
    low     up 10 places, or +5 match points
    off     location is ignored

A posting elsewhere in the state moves half as far as one in the city. With a distance like
"Within 50 miles", the location in the search box is a filter instead (only postings there);
this ranking applies when the distance is "Any" or the box is empty (views._nearby_first).

The same patterns run in SQL (rank_expression, for ordering every result) and in Python
(rank, for the "Near you" tag on the cards shown), so the two always agree.
"""
import re

from django.db.models import Case, IntegerField, Q, Value, When

from accounts.models import LocationWeight

CITY, STATE = 2, 1

# Places a city posting moves up the list (a state posting moves half as far).
PLACES_UP = {LocationWeight.MEDIUM: 50, LocationWeight.LOW: 10}
# Points added to a city posting's match score when sorting by best match (half for the state).
# Only the order changes: the score shown on the card stays the real one.
MATCH_POINTS = {LocationWeight.MEDIUM: 15, LocationWeight.LOW: 5}

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}
_BY_NAME = {name.lower(): abbr for abbr, name in STATES.items()}


def _state(text):
    """"MT", "mt", "Montana" or "MT 59801" -> "MT"; anything else -> ""."""
    text = " ".join(text.split())
    if text.lower() in _BY_NAME:
        return _BY_NAME[text.lower()]
    first = text.split(" ")[0].upper() if text else ""
    return first if first in STATES else ""


def parse(text):
    """A typed location -> (city, state abbreviation), either possibly "".

    "Missoula, MT" -> ("Missoula", "MT");  "Montana" -> ("", "MT");  "Missoula" -> ("Missoula", "")
    """
    parts = [part.strip() for part in text.split(",") if part.strip()]
    if not parts:
        return "", ""
    if len(parts) == 1:
        state = _state(parts[0])
        return ("", state) if state else (parts[0], "")
    return parts[0], _state(parts[1])


def _whole_word(text):
    """A regex for text as a whole word: "kansas" doesn't match "Arkansas"."""
    return r"(^|[^A-Za-z])" + re.escape(text) + r"([^A-Za-z]|$)"


class Nearby:
    """How near each posting is to one location, and how far that moves it up."""

    def __init__(self, location, weight):
        self.location = location
        self.weight = weight
        self.city, self.state = parse(location)
        self.state_name = STATES.get(self.state, "")
        # City and state names in any case; the abbreviation only in capitals, so "OR",
        # "IN" and "ME" don't match the words "or", "in" and "me".
        self._city = re.compile(_whole_word(self.city), re.I) if self.city else None
        self._abbr = re.compile(_whole_word(self.state)) if self.state else None
        self._name = re.compile(_whole_word(self.state_name), re.I) if self.state else None

    @classmethod
    def for_user(cls, user):
        """The user's home location, or None when there isn't one or it's turned off."""
        if not user.is_authenticated or user.location_weight == LocationWeight.OFF:
            return None
        nearby = cls(user.home_location, user.location_weight)
        return nearby if nearby.city or nearby.state else None

    @property
    def needs_every_id(self):
        """Moving postings up by places needs the whole ordered list; "high" can be done
        in SQL while paging (see search_jobs)."""
        return self.weight in PLACES_UP

    def rank(self, location):
        """CITY, STATE or 0 for one posting's location text."""
        location = location or ""
        if self._city and self._city.search(location):
            return CITY
        if self._abbr and (self._abbr.search(location) or self._name.search(location)):
            return STATE
        return 0

    def rank_expression(self):
        """The same as rank(), in SQL: annotate(near=...). The cheap "contains" runs first so
        the regex only checks postings that might match."""
        whens = []
        if self.city:
            whens.append(When(
                Q(location__icontains=self.city) & Q(location__iregex=_whole_word(self.city)),
                then=Value(CITY),
            ))
        if self.state:
            whens.append(When(
                (Q(location__contains=self.state) & Q(location__regex=_whole_word(self.state)))
                | (Q(location__icontains=self.state_name) & Q(location__iregex=_whole_word(self.state_name))),
                then=Value(STATE),
            ))
        return Case(*whens, default=Value(0), output_field=IntegerField())

    def match_bonus(self, rank):
        """Extra match points for sorting by best match (0 for "high": it groups instead)."""
        return MATCH_POINTS.get(self.weight, 0) * rank / CITY

    def reorder(self, ids, ranks, by_match=False):
        """Move nearby postings up a list already in the chosen order.

        ranks: {id: CITY, STATE or 0}. by_match: the list was sorted by match score with
        match_bonus added, which already moved them, so only "high" changes it further.
        """
        if self.weight == LocationWeight.HIGH:
            return sorted(ids, key=lambda pk: -ranks[pk])  # stable: keeps the order within each group
        if by_match or self.weight not in PLACES_UP:
            return ids
        places = PLACES_UP[self.weight]

        def position(i):
            moved = places * ranks[ids[i]] / CITY
            # The extra half puts a moved posting just above the one now at its new place.
            return i - moved - 0.5 if moved else i

        return [ids[i] for i in sorted(range(len(ids)), key=position)]

    def label(self, rank):
        """The tag on a result card."""
        if rank == CITY:
            return "Near you"
        if rank == STATE:
            return f"In {self.state_name}"
        return ""

    def summary(self):
        """For the results heading: what the location is doing."""
        if self.weight == LocationWeight.HIGH:
            return f"jobs near {self.location} first"
        if self.weight == LocationWeight.MEDIUM:
            return f"jobs near {self.location} ranked much higher"
        return f"jobs near {self.location} ranked a bit higher"
