"""Text helpers for resume matching, ported unchanged from the prototype (app/text.py):
tokenizing + stemming, the skill vocabulary, phrase matching and TF-IDF similarity.

Postings and resumes both go through the same functions, so their stored skills and
terms can be compared directly (see features.py and JOB_DATA.md, "Resumes and match scores").
"""
import hashlib
import math
import re
import struct
from collections import Counter

STOPWORDS = set("""
a an and are as at be been by for from has have in is it its of on or that the this to was were will with
you your we our us they their them i me my he she his her not but if so do does did can could would should
may might must shall about into over than then there these those what which who whom why how all any each
other some such no nor only own same too very just also more most etc per via within across using use used
work working team teams role job position candidate candidates experience years year strong ability able
including include includes new well help across company opportunity looking join plus preferred required
""".split())

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#./-]*[a-z0-9+#]|[a-z0-9]")


def tokens(s):
    return [t for t in TOKEN_RE.findall((s or "").lower()) if t not in STOPWORDS and len(t) > 1]


def stem(t):
    for suf in ("ing", "ers", "er", "es", "s", "ed"):
        if len(t) > len(suf) + 3 and t.endswith(suf):
            return t[: -len(suf)]
    return t


def stems(s):
    return [stem(t) for t in tokens(s)]


def split_phrases(s):
    if not s:
        return []
    items = s if isinstance(s, list) else re.split(r"[,;\n]", s)
    return [i.strip() for i in items if i and i.strip()]


def phrase_in(phrase, text_stems, text_lower):
    """1.0 if the phrase appears verbatim, else the fraction of its words present."""
    p = phrase.lower().strip()
    if not p:
        return 0.0
    if re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", text_lower):
        return 1.0
    ps = [stem(t) for t in TOKEN_RE.findall(p) if t not in STOPWORDS]
    if not ps:
        return 0.0
    return sum(1 for t in ps if t in text_stems) / len(ps)


class TfIdf:
    """Tiny TF-IDF over a corpus of documents (the prototype's version).

    Search uses the vectorized copy in score.tfidf_cosines, which gives the same numbers
    much faster; this one is kept as the reference the tests compare against.
    """

    def __init__(self, docs):
        self.n = len(docs) or 1
        df = Counter()
        for d in docs:
            df.update(set(d))
        self.idf = {t: math.log((1 + self.n) / (1 + c)) + 1 for t, c in df.items()}

    def vec(self, doc):
        tf = Counter(doc)
        v = {t: (1 + math.log(c)) * self.idf.get(t, math.log(1 + self.n) + 1) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    @staticmethod
    def cosine(a, b):
        if len(a) > len(b):
            a, b = b, a
        return sum(x * b.get(t, 0.0) for t, x in a.items())


# The skill vocabulary used for resume parsing and skill-overlap scoring (from the prototype).
SKILL_LIST = sorted(set("""
python|java|c++|c#|golang|rust|javascript|typescript|ruby|php|swift|kotlin|scala|matlab|sql|bash|
html|css|react|angular|vue|node.js|django|flask|fastapi|spring boot|.net|next.js|graphql|grpc|rest api|
aws|azure|gcp|docker|kubernetes|terraform|ansible|linux|git|ci/cd|jenkins|github actions|
postgresql|mysql|mongodb|redis|kafka|spark|hadoop|airflow|snowflake|databricks|
pandas|numpy|scipy|scikit-learn|tensorflow|pytorch|keras|opencv|machine learning|deep learning|
computer vision|nlp|llm|reinforcement learning|data analysis|data science|statistics|tableau|power bi|excel|
ros|ros2|gazebo|slam|path planning|motion planning|controls|control systems|kalman filter|sensor fusion|
lidar|radar|perception|localization|autonomy|robotics|embedded systems|embedded c|rtos|fpga|vhdl|verilog|
microcontrollers|arduino|raspberry pi|pcb design|altium|kicad|solidworks|catia|siemens nx|creo|autocad|ansys|
fea|cfd|simulink|labview|gnc|avionics|rf|signal processing|dsp|firmware|
mechanical design|manufacturing|cad|gd&t|3d printing|cnc|thermal analysis|structural analysis|
systems engineering|requirements|verification|validation|test engineering|do-178|mil-std|
salesforce|hubspot|crm|cold calling|prospecting|lead generation|account management|b2b|saas|negotiation|
business development|customer success|marketing|seo|sales operations|gong|zoominfo|
project management|agile|scrum|jira|confluence|communication|leadership
""".replace(chr(10), "").split("|")) - {""})

# One regex for the whole vocabulary. The lookahead makes matches overlap, so each skill
# is found wherever the prototype's one-regex-per-skill loop would find it, ~50x faster.
_SKILLS_RE = re.compile(
    r"(?=(?<![a-z0-9+#])(" + "|".join(re.escape(s) for s in sorted(SKILL_LIST, key=len, reverse=True))
    + r")(?![a-z0-9+#]))"
)


def find_skills(text):
    """Vocabulary skills mentioned in `text`, sorted (same result as the prototype's find_skills)."""
    return sorted(set(_SKILLS_RE.findall((text or "").lower())))


# ---------------------------------------------------------------- stored term index
# Each posting / resume stores its stem counts as a compact blob (JobPosting.match_terms,
# Resume.match_terms) so search doesn't re-tokenize thousands of descriptions:
#   uint32 text length | uint32 n | n x int64 term hash | n x uint16 count

_HEADER = struct.Struct("<II")


def term_hash(term):
    return int.from_bytes(hashlib.blake2b(term.encode(), digest_size=8).digest(), "little", signed=True)


def encode_terms(text_stems, text_length, cache=None):
    """Pack Counter(text_stems) as bytes. `cache` is an optional {term: hash} dict."""
    import numpy as np

    counts = Counter(text_stems)
    if cache is None:
        cache = {}
    hashes = np.empty(len(counts), dtype="<i8")
    values = np.empty(len(counts), dtype="<u2")
    for i, (term, count) in enumerate(counts.items()):
        h = cache.get(term)
        if h is None:
            h = cache[term] = term_hash(term)
        hashes[i] = h
        values[i] = min(count, 65535)
    return _HEADER.pack(min(text_length, 2**32 - 1), len(counts)) + hashes.tobytes() + values.tobytes()


def text_length(blob):
    """Length of the text a blob was built from (the posting's description)."""
    return _HEADER.unpack_from(blob)[0]


def decode_terms(blob):
    """(hashes int64 array, counts float array, text length) from encode_terms output."""
    import numpy as np

    length, n = _HEADER.unpack_from(blob)
    start = _HEADER.size
    hashes = np.frombuffer(blob, dtype="<i8", count=n, offset=start)
    counts = np.frombuffer(blob, dtype="<u2", count=n, offset=start + 8 * n).astype(float)
    return hashes, counts, length
