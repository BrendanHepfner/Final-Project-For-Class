"""Where places are, so search can find jobs near a city.

Works from the location text on each posting ("Missoula, MT", "Boston, Massachusetts, USA;
Remote - USA") and a list of cities with their coordinates in data/cities.tsv.gz. Nothing
is sent anywhere. The city list is from GeoNames (https://www.geonames.org), CC BY 4.0,
trimmed to cities with 1,000 or more people.
"""
import gzip
import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .scraper.dedupe import US_STATES

CITY_FILE = Path(__file__).resolve().parent / "data" / "cities.tsv.gz"
STATE_CODES = set(US_STATES.values())
STATE_NAMES = {code: name.title() for name, code in US_STATES.items()}

# How postings write countries -> the city list's two-letter codes.
COUNTRIES = {
    "united states": "US", "united states of america": "US", "usa": "US", "us": "US",
    "united kingdom": "GB", "uk": "GB", "england": "GB", "scotland": "GB", "canada": "CA",
    "india": "IN", "germany": "DE", "france": "FR", "spain": "ES", "italy": "IT",
    "netherlands": "NL", "ireland": "IE", "poland": "PL", "australia": "AU", "new zealand": "NZ",
    "japan": "JP", "china": "CN", "south korea": "KR", "singapore": "SG", "brazil": "BR",
    "mexico": "MX", "colombia": "CO", "argentina": "AR", "chile": "CL", "peru": "PE",
    "sweden": "SE", "norway": "NO", "denmark": "DK", "finland": "FI", "switzerland": "CH",
    "austria": "AT", "belgium": "BE", "portugal": "PT", "romania": "RO", "bulgaria": "BG",
    "hungary": "HU", "czech republic": "CZ", "czechia": "CZ", "israel": "IL", "turkey": "TR",
    "south africa": "ZA", "philippines": "PH", "malaysia": "MY", "indonesia": "ID",
    "vietnam": "VN", "thailand": "TH", "taiwan": "TW", "united arab emirates": "AE",
}
CANADIAN_PROVINCES = {"on", "qc", "bc", "ab", "mb", "sk", "ns", "nb", "nl", "pe"}
# Short names people and job boards use -> (city, state)
ALIASES = {
    "nyc": ("new york city", "ny"), "new york": ("new york city", "ny"),
    "sf": ("san francisco", "ca"), "washington dc": ("washington", "dc"),
}


def _clean(text):
    """Lower case, no accents or punctuation: "St. Louis" -> "st louis"."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    text = text.replace(".", "").replace("'", "")
    text = " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())
    return re.sub(r"^saint ", "st ", text)


@lru_cache(maxsize=1)
def _cities():
    """{cleaned name: [(population, country, state, lat, lon), ...]}, biggest first."""
    cities = {}
    with gzip.open(CITY_FILE, "rt", encoding="utf-8") as f:
        for line in f:
            name, plain, country, state, lat, lon, population = line.rstrip("\n").split("\t")
            entry = (int(population), country, state.lower(), float(lat), float(lon))
            for key in {_clean(name), _clean(plain)} - {""}:
                cities.setdefault(key, []).append(entry)
    for entries in cities.values():
        entries.sort(reverse=True)
    return cities


def _find_city(name, state="", country=""):
    if name in ALIASES and state in ("", ALIASES[name][1]) and country in ("", "US"):
        name, state = ALIASES[name]
    for entry in _cities().get(name, ()):
        if state and (entry[1] != "US" or entry[2] != state):
            continue
        if country and entry[1] != country:
            continue
        return entry
    return None


def _read_place(text):
    """One place as written -> (city entry or None, US state code or "")."""
    text = re.sub(r"\([^)]*\)", " ", text)                     # "(Hybrid)", "(FR)"
    text = re.sub(r"(?i)\b(remote|hybrid|on-?site)\b", " ", text)
    text = re.sub(r"^\s*US\s*-\s*", "", text)                  # "US-San Francisco"
    text = text.split(" - ")[0] if "," in text.split(" - ")[0] else text.replace(" - ", ",")
    parts = [p for p in (_clean(p) for p in text.split(",")) if p]
    if len(parts) > 1 and parts[0] in COUNTRIES:               # "US, CA, Santa Clara"
        parts.reverse()

    state = country = ""
    while len(parts) > 1:
        last = parts[-1]
        if last in STATE_CODES and not state:
            state = last
        elif last in US_STATES and not state:
            state = US_STATES[last]
        elif last in COUNTRIES:
            country = COUNTRIES[last]
        elif last in CANADIAN_PROVINCES:
            country = "CA"
        else:
            break
        parts.pop()
    if country and country != "US":
        state = ""                                             # "Matera, MT, Italy" isn't Montana
    if not parts:
        return None, state

    name = parts[0]
    if len(parts) == 1 and not state and not country:
        if name in US_STATES and name not in ALIASES:          # just "Montana"
            return None, US_STATES[name]
        if name in STATE_CODES and name not in ALIASES:        # just "MT"
            return None, name
        if name in COUNTRIES:
            return None, ""
    city = _find_city(name, state, country)
    if city and city[1] == "US":
        state = city[2]
    return city, state


@lru_cache(maxsize=40000)
def _read_location(location):
    """A posting's whole location text -> (coordinates of each city in it, US states in it)."""
    points, states = [], set()
    for piece in re.split(r";|\||/|\s(?:or|OR|and)\s", location or ""):
        listed = [_clean(p) for p in piece.split(",")]
        if len(listed) > 2 and all(name in US_STATES for name in listed):
            states.update(US_STATES[name] for name in listed)  # "Montana, Idaho, Wyoming"
            continue
        city, state = _read_place(piece)
        if city:
            points.append((city[3], city[4]))
        if state:
            states.add(state)
    return tuple(points), frozenset(states)


@dataclass(frozen=True)
class Place:
    """What someone typed in the location box: a city (with coordinates) or a US state."""
    point: tuple = None   # (lat, lon) for a city
    state: str = ""       # two-letter code for a state

    @property
    def is_city(self):
        return self.point is not None


def find(text):
    """The city or state meant by `text`, or None if it's neither ("Europe", "Miss")."""
    city, state = _read_place((text or "").strip())
    if city:
        return Place(point=(city[3], city[4]))
    # A state only when that is all they typed, so a misspelled city doesn't become its state.
    whole = _clean(text)
    if state and (whole in US_STATES or whole in STATE_CODES):
        return Place(state=state)
    return None


def _miles(a, b):
    """Straight-line miles between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def distance(place, location):
    """Miles from a city to the nearest city in a posting's location, or None if unknown."""
    points, _ = _read_location(location)
    if not place.is_city or not points:
        return None
    return min(_miles(place.point, point) for point in points)


def in_state(code, location):
    return code in _read_location(location)[1]


def distance_label(miles):
    if miles < 1:
        return "less than 1 mile away"
    whole = round(miles)
    return f"{whole:,} mile{'' if whole == 1 else 's'} away"
