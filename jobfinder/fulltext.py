"""Full-text search over postings, using SQLite's FTS5 (table jobfinder_fts).

The table indexes the words in each posting's title, company and description, so a keyword
search doesn't read every description. Database triggers keep it in sync with every kind of
write, including bulk ones. ensure() creates it all, and runs after every `migrate`: some
migrations rebuild the postings table, which silently drops its triggers.

A word matches the words that start with it: "intern" finds "interns" and "internship".
"""
import re

from django.db import connections
from django.db.models import Q
from django.db.models.expressions import RawSQL

TABLE = "jobfinder_fts"
POSTINGS = "jobfinder_jobposting"

_INSERT = (f"INSERT INTO {TABLE}(rowid, title, company, description) "
           "VALUES (new.id, new.title, new.company, new.description);")
_REMOVE = (f"INSERT INTO {TABLE}({TABLE}, rowid, title, company, description) "
           "VALUES ('delete', old.id, old.title, old.company, old.description);")

# Name -> SQL. tokenchars keeps "c++" and "c#" whole; other punctuation separates words.
OBJECTS = {
    TABLE: (f"CREATE VIRTUAL TABLE {TABLE} USING fts5(title, company, description, "
            f"content='{POSTINGS}', content_rowid='id', tokenize=\"unicode61 tokenchars '+#'\")"),
    f"{TABLE}_insert": f"CREATE TRIGGER {TABLE}_insert AFTER INSERT ON {POSTINGS} BEGIN {_INSERT} END",
    f"{TABLE}_delete": f"CREATE TRIGGER {TABLE}_delete AFTER DELETE ON {POSTINGS} BEGIN {_REMOVE} END",
    f"{TABLE}_update": (f"CREATE TRIGGER {TABLE}_update AFTER UPDATE OF title, company, description "
                        f"ON {POSTINGS} BEGIN {_REMOVE} {_INSERT} END"),
}


def ensure(using="default", **kwargs):
    """Create the index and its triggers unless they are already there (post_migrate handler)."""
    connection = connections[using]
    if connection.vendor != "sqlite":
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT name, sql FROM sqlite_master WHERE name LIKE %s", [TABLE + "%"])
        found = dict(cursor.fetchall())
        if all(found.get(name) == sql for name, sql in OBJECTS.items()):
            return
        for name in OBJECTS:
            if name in found:
                cursor.execute(f"DROP {'TABLE' if name == TABLE else 'TRIGGER'} {name}")
        if POSTINGS not in connection.introspection.table_names(cursor):
            return  # every jobfinder migration was undone
        for sql in OBJECTS.values():
            cursor.execute(sql)
        cursor.execute(f"INSERT INTO {TABLE}({TABLE}) VALUES ('rebuild')")  # a few seconds


def _words(query):
    stripped = (w.strip(",;:!?\"'()[]") for w in query.split())
    return [w for w in stripped if any(c.isalnum() or c in "+#" for c in w)]


def _matching(words, column=None):
    expression = " AND ".join('"' + w.replace('"', '""') + '"*' for w in words)
    if column:
        expression = f"{column} : ({expression})"
    return Q(pk__in=RawSQL(f"SELECT rowid FROM {TABLE} WHERE {TABLE} MATCH %s", [expression]))


def keyword_filters(query):
    """(postings with every word somewhere, postings with every word in the title) as Q objects."""
    words = _words(query)
    anywhere, in_title = Q(), Q()
    if words:
        anywhere, in_title = _matching(words), _matching(words, "title")
    # The index ignores most punctuation, so ".net" would find "net". Check those words as
    # written too. (Only the postings found above are read for this.)
    for word in words or query.split():
        if not words or re.search(r"[^\w+#]|_", word):
            anywhere &= Q(title__icontains=word) | Q(company__icontains=word) | Q(description__icontains=word)
            in_title &= Q(title__icontains=word)
    return anywhere, in_title
