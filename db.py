"""SQLite storage for bills, their text versions, accounts, annotations and votes.

The file is created on first run. Set DB_PATH in .env to keep it elsewhere.
"""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

# Party -> the colour its votes are counted under.
PARTIES = {"left": "blue", "moderate": "purple", "conservative": "red"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    party         TEXT NOT NULL CHECK (party IN ('left', 'moderate', 'conservative')),
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS bills (
    id                 INTEGER PRIMARY KEY,
    congress           INTEGER NOT NULL,
    type               TEXT NOT NULL,
    number             INTEGER NOT NULL,
    title              TEXT NOT NULL,
    latest_action      TEXT,
    latest_action_date TEXT,
    policy_area        TEXT,                  -- official category, known once the bill is opened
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
    user_id      INTEGER REFERENCES users (id),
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

-- annotation_id has no foreign key on purpose: votes outlive a deleted note, so
-- nobody can repair their score by deleting the notes that hurt it.
CREATE TABLE IF NOT EXISTS votes (
    annotation_id TEXT NOT NULL,
    voter_id      INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    author_id     INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    value         INTEGER NOT NULL CHECK (value IN (-1, 1)),
    PRIMARY KEY (annotation_id, voter_id)
);
CREATE INDEX IF NOT EXISTS votes_author ON votes (author_id);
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
        # Databases made before accounts existed lack this column.
        if "user_id" not in [r["name"] for r in c.execute("PRAGMA table_info(annotations)")]:
            c.execute("ALTER TABLE annotations ADD COLUMN user_id INTEGER REFERENCES users (id)")
        if "policy_area" not in [r["name"] for r in c.execute("PRAGMA table_info(bills)")]:
            c.execute("ALTER TABLE bills ADD COLUMN policy_area TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS annotations_user ON annotations (user_id)")


def create_user(username, password_hash, party):
    """Returns the new user's id, or None if the name is taken."""
    with connect() as c:
        user_id = c.execute("""INSERT INTO users (username, password_hash, party) VALUES (?, ?, ?)
                               ON CONFLICT DO NOTHING RETURNING id""", (username, password_hash, party)).fetchone()
        if user_id is None:
            return None
        # Notes made before accounts existed go to the first person to sign up.
        if c.execute("SELECT count(*) FROM users").fetchone()[0] == 1:
            c.execute("UPDATE annotations SET user_id = ? WHERE user_id IS NULL", (user_id["id"],))
        return user_id["id"]


def find_login(username):
    with connect() as c:
        return c.execute("SELECT id, password_hash FROM users WHERE username = ?", (username,)).fetchone()


def create_session(token_hash, user_id, days):
    with connect() as c:
        c.execute("DELETE FROM sessions WHERE expires_at <= unixepoch()")
        c.execute("INSERT INTO sessions VALUES (?, ?, unixepoch() + ?)", (token_hash, user_id, days * 86400))


def delete_session(token_hash):
    with connect() as c:
        c.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def session_user(token_hash):
    with connect() as c:
        return c.execute("""SELECT u.id, u.username, u.party FROM sessions s JOIN users u ON u.id = s.user_id
                            WHERE s.token_hash = ? AND s.expires_at > unixepoch()""", (token_hash,)).fetchone()


def _score(c, author_id):
    score = dict.fromkeys(PARTIES.values(), 0)
    for row in c.execute("""SELECT u.party, SUM(v.value) AS total FROM votes v JOIN users u ON u.id = v.voter_id
                            WHERE v.author_id = ? GROUP BY u.party""", (author_id,)):
        score[PARTIES[row["party"]]] = row["total"]
    return score


def score(author_id):
    """Trust score: votes for minus votes against, counted separately for each party's voters."""
    with connect() as c:
        return _score(c, author_id)


def vote(annotation_id, voter_id, value):
    """Sets a vote (1, -1, or 0 to withdraw). Returns the author's new score, or None if not allowed."""
    with connect() as c:
        note = c.execute("""SELECT user_id FROM annotations
                            WHERE id = ? AND status = 'published' AND user_id != ?""",
                         (annotation_id, voter_id)).fetchone()
        if not note:
            return None
        if value:
            c.execute("""INSERT INTO votes VALUES (?, ?, ?, ?) ON CONFLICT (annotation_id, voter_id)
                         DO UPDATE SET value = excluded.value, author_id = excluded.author_id""",
                      (annotation_id, voter_id, note["user_id"], value))
        else:
            c.execute("DELETE FROM votes WHERE annotation_id = ? AND voter_id = ?", (annotation_id, voter_id))
        return _score(c, note["user_id"])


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


def save_policy_area(congress, bill_type, number, policy_area):
    with connect() as c:
        c.execute("UPDATE bills SET policy_area = ? WHERE congress = ? AND type = ? AND number = ?",
                  (policy_area, congress, bill_type, number))


def policy_areas(congress):
    """{(type, number): official category} for the bills of one Congress where it is known."""
    with connect() as c:
        return {(r["type"], r["number"]): r["policy_area"] for r in c.execute(
            "SELECT type, number, policy_area FROM bills WHERE congress = ? AND policy_area IS NOT NULL", (congress,))}


def _bill_id(c, congress, bill_type, number):
    return c.execute("SELECT id FROM bills WHERE congress = ? AND type = ? AND number = ?",
                     (congress, bill_type, number)).fetchone()["id"]


def save_versions(congress, bill_type, number, versions):
    with connect() as c:
        bill_id = _bill_id(c, congress, bill_type, number)
        c.executemany("""
            INSERT INTO bill_versions (id, bill_id, name, date, source_url) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (id) DO UPDATE SET bill_id = excluded.bill_id,
                name = excluded.name, date = excluded.date, source_url = excluded.source_url""",
                      [(v["id"], bill_id, v["name"], v["date"], v["url"]) for v in versions])


def get_text(version_id):
    with connect() as c:
        row = c.execute("SELECT text FROM bill_versions WHERE id = ?", (version_id,)).fetchone()
        return row and row["text"]


def save_text(version_id, text):
    with connect() as c:
        c.execute("UPDATE bill_versions SET text = ? WHERE id = ?", (text, version_id))


_ANNOTATIONS = """
    SELECT a.*, b.congress, b.type, b.number, b.title
    FROM annotations a
    JOIN bill_versions v ON v.id = a.version_id
    JOIN bills b ON b.id = v.bill_id """


def _annotation(r):
    return {
        "id": r["id"],
        "doc": {"congress": str(r["congress"]), "type": r["type"], "number": str(r["number"]), "title": r["title"]},
        "version": r["version_id"], "start": r["start_offset"], "end": r["end_offset"],
        "quote": r["quote"], "color": r["color"], "note": r["note"],
        "status": r["status"], "createdAt": r["created_at"],
    }


def own_annotations(user_id):
    with connect() as c:
        return [_annotation(r) for r in c.execute(_ANNOTATIONS + "WHERE a.user_id = ? ORDER BY a.created_at", (user_id,))]


def public_annotations(version_id, viewer_id):
    """Other people's published notes. Of the author, only the trust score may leave this function."""
    with connect() as c:
        rows = c.execute(_ANNOTATIONS + """WHERE a.version_id = ? AND a.status = 'published' AND a.user_id IS NOT ?
                                           ORDER BY a.start_offset""", (version_id, viewer_id)).fetchall()
        scores = {author: _score(c, author) for author in {r["user_id"] for r in rows}}
        votes = dict(c.execute("SELECT annotation_id, value FROM votes WHERE voter_id = ?", (viewer_id,)).fetchall())
        return [{**_annotation(r), "score": scores[r["user_id"]], "myVote": votes.get(r["id"], 0)} for r in rows]


def save_annotation(a, user_id):
    """Creates the annotation, or updates its color, note and status. False if it is someone else's."""
    doc = a["doc"]
    with connect() as c:
        # Notes imported from a browser can refer to a bill the server has not seen yet.
        c.execute("INSERT INTO bills (congress, type, number, title) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                  (doc["congress"], doc["type"], doc["number"], doc["title"]))
        c.execute("INSERT INTO bill_versions (id, bill_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                  (a["version"], _bill_id(c, doc["congress"], doc["type"], doc["number"])))
        return c.execute("""
            INSERT INTO annotations (id, user_id, status, version_id, start_offset, end_offset, quote, color, note, created_at)
            VALUES (:id, :user_id, :status, :version, :start, :end, :quote, :color, :note, :createdAt)
            ON CONFLICT (id) DO UPDATE SET color = excluded.color, note = excluded.note,
                status = CASE annotations.status WHEN 'hidden' THEN 'hidden' ELSE excluded.status END,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE annotations.user_id = excluded.user_id""",
                         {"user_id": user_id, "status": "published" if a.get("status") == "published" else "draft",
                          **{k: a[k] for k in ("id", "version", "start", "end", "quote", "color", "note", "createdAt")}}
                         ).rowcount > 0


def delete_annotation(annotation_id, user_id):
    with connect() as c:
        c.execute("DELETE FROM annotations WHERE id = ? AND user_id = ?", (annotation_id, user_id))
