"""SQLite storage for bills, their text versions and annotations.

The file is created on first run. Set DB_PATH in .env to keep it elsewhere.
"""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS bills (
    id                 INTEGER PRIMARY KEY,
    congress           INTEGER NOT NULL,
    type               TEXT NOT NULL,
    number             INTEGER NOT NULL,
    title              TEXT NOT NULL,
    latest_action      TEXT,
    latest_action_date TEXT,
    updated_at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (congress, type, number)
);

CREATE TABLE IF NOT EXISTS bill_versions (
    id         TEXT PRIMARY KEY,              -- Congress.gov file name, e.g. BILLS-119hr1enr
    bill_id    INTEGER NOT NULL REFERENCES bills (id),
    name       TEXT,
    date       TEXT,
    source_url TEXT,
    text       TEXT                           -- NULL until someone opens this version
);
CREATE INDEX IF NOT EXISTS bill_versions_bill ON bill_versions (bill_id);

CREATE TABLE IF NOT EXISTS annotations (
    id           TEXT PRIMARY KEY,
    version_id   TEXT NOT NULL REFERENCES bill_versions (id),
    -- Offsets count UTF-16 units, as JavaScript strings do. Python counts differently
    -- when a text has characters outside the basic plane, such as emoji.
    start_offset INTEGER NOT NULL CHECK (start_offset >= 0),
    end_offset   INTEGER NOT NULL,
    quote        TEXT NOT NULL,
    color        TEXT NOT NULL CHECK (color IN ('red', 'blue')),
    note         TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'hidden')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (end_offset > start_offset)
);
CREATE INDEX IF NOT EXISTS annotations_version ON annotations (version_id, start_offset);
"""


def path():
    return Path(os.environ.get("DB_PATH") or Path(__file__).resolve().parent / "glasslaw.db")


@contextmanager
def connect():
    """One connection per use: commits on success, rolls back on error, always closes."""
    connection = sqlite3.connect(path(), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init():
    with connect() as c:
        c.execute("PRAGMA journal_mode = WAL")
        c.executescript(SCHEMA)


def save_bills(bills):
    with connect() as c:
        c.executemany("""
            INSERT INTO bills (congress, type, number, title, latest_action, latest_action_date)
            VALUES (:congress, :type, :number, :title, :action, :action_date)
            ON CONFLICT (congress, type, number) DO UPDATE SET
                title = excluded.title, latest_action = excluded.latest_action,
                latest_action_date = excluded.latest_action_date,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')""",
                      [{"congress": b["congress"], "type": b["type"], "number": b["number"], "title": b["title"],
                        "action": b["action"].get("text"), "action_date": b["action"].get("actionDate")}
                       for b in bills])


def _bill_id(c, congress, bill_type, number):
    return c.execute("SELECT id FROM bills WHERE congress = ? AND type = ? AND number = ?",
                     (congress, bill_type, number)).fetchone()["id"]


def save_versions(congress, bill_type, number, versions):
    with connect() as c:
        bill_id = _bill_id(c, congress, bill_type, number)
        c.executemany("""
            INSERT INTO bill_versions (id, bill_id, name, date, source_url) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                name = excluded.name, date = excluded.date, source_url = excluded.source_url""",
                      [(v["id"], bill_id, v["name"], v["date"], v["url"]) for v in versions])


def get_text(version_id):
    with connect() as c:
        row = c.execute("SELECT text FROM bill_versions WHERE id = ?", (version_id,)).fetchone()
        return row and row["text"]


def save_text(version_id, text):
    with connect() as c:
        c.execute("UPDATE bill_versions SET text = ? WHERE id = ?", (text, version_id))


def list_annotations():
    with connect() as c:
        rows = c.execute("""
            SELECT a.*, b.congress, b.type, b.number, b.title
            FROM annotations a
            JOIN bill_versions v ON v.id = a.version_id
            JOIN bills b ON b.id = v.bill_id
            ORDER BY a.created_at""").fetchall()
    return [{
        "id": r["id"],
        "doc": {"congress": str(r["congress"]), "type": r["type"], "number": str(r["number"]), "title": r["title"]},
        "version": r["version_id"], "start": r["start_offset"], "end": r["end_offset"],
        "quote": r["quote"], "color": r["color"], "note": r["note"], "createdAt": r["created_at"],
    } for r in rows]


def save_annotation(a):
    """Creates the annotation, or updates its color and note if it exists."""
    doc = a["doc"]
    with connect() as c:
        # Notes imported from a browser can refer to a bill the server has not seen yet.
        c.execute("INSERT INTO bills (congress, type, number, title) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                  (doc["congress"], doc["type"], doc["number"], doc["title"]))
        c.execute("INSERT INTO bill_versions (id, bill_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                  (a["version"], _bill_id(c, doc["congress"], doc["type"], doc["number"])))
        c.execute("""
            INSERT INTO annotations (id, version_id, start_offset, end_offset, quote, color, note, created_at)
            VALUES (:id, :version, :start, :end, :quote, :color, :note, :createdAt)
            ON CONFLICT (id) DO UPDATE SET color = excluded.color, note = excluded.note,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')""",
                  {k: a[k] for k in ("id", "version", "start", "end", "quote", "color", "note", "createdAt")})


def delete_annotation(annotation_id):
    with connect() as c:
        c.execute("DELETE FROM annotations WHERE id = ?", (annotation_id,))
