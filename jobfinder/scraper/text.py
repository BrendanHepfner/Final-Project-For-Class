"""Text helpers shared by the job sources."""
import html
import re
from datetime import date, datetime, timezone

from django.utils.dateparse import parse_date, parse_datetime


def strip_html(s):
    """Turn an HTML job description into plain text with paragraph breaks kept."""
    if not s:
        return ""
    # Some boards (Greenhouse) escape their HTML twice.
    s = html.unescape(html.unescape(s))
    s = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<li[^>]*>", "\n• ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()


def to_date(value):
    """Read a date from an ISO string, a datetime, or epoch milliseconds. None if unreadable."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date()
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    try:
        parsed = parse_datetime(text)
        if parsed:
            return parsed.date()
        return parse_date(text[:10])
    except ValueError:
        return None


def to_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
