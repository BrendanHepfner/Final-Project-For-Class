"""Small text utilities: tokenizing, TF-IDF similarity, keyword matching, skill vocabulary."""
import html
import math
import re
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


def strip_html(s: str) -> str:
    if not s:
        return ""
    s = html.unescape(html.unescape(s))
    s = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<li[^>]*>", "\n• ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


def tokens(s: str) -> list[str]:
    return [t for t in TOKEN_RE.findall((s or "").lower()) if t not in STOPWORDS and len(t) > 1]


def stem(t: str) -> str:
    for suf in ("ing", "ers", "er", "es", "s", "ed"):
        if len(t) > len(suf) + 3 and t.endswith(suf):
            return t[: -len(suf)]
    return t


def stems(s: str) -> list[str]:
    return [stem(t) for t in tokens(s)]


def split_phrases(s: str | list | None) -> list[str]:
    if not s:
        return []
    if isinstance(s, list):
        items = s
    else:
        items = re.split(r"[,;\n]", s)
    return [i.strip() for i in items if i and i.strip()]


def phrase_in(phrase: str, text_stems: set[str], text_lower: str) -> float:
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
    """Tiny TF-IDF over a corpus of documents, for cosine similarity to a query document."""

    def __init__(self, docs: list[list[str]]):
        self.n = len(docs) or 1
        df = Counter()
        for d in docs:
            df.update(set(d))
        self.idf = {t: math.log((1 + self.n) / (1 + c)) + 1 for t, c in df.items()}

    def vec(self, doc: list[str]) -> dict[str, float]:
        tf = Counter(doc)
        v = {t: (1 + math.log(c)) * self.idf.get(t, math.log(1 + self.n) + 1) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    @staticmethod
    def cosine(a: dict, b: dict) -> float:
        if len(a) > len(b):
            a, b = b, a
        return sum(x * b.get(t, 0.0) for t, x in a.items())


# A modest skill vocabulary used for heuristic resume parsing and skill-overlap scoring.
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


def find_skills(text: str) -> list[str]:
    low = " " + (text or "").lower() + " "
    found = []
    for sk in SKILL_LIST:
        if re.search(r"(?<![a-z0-9+#])" + re.escape(sk) + r"(?![a-z0-9+#])", low):
            found.append(sk)
    return found
