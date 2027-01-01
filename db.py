"""Storage for bills, their text versions, accounts, annotations, votes, replies, notifications and reports.

Uses PostgreSQL when DATABASE_URL is set, as it is online. Otherwise it uses a SQLite file,
created on first run; set DB_PATH in .env to keep that elsewhere. Every query below runs on
both, so write :name for parameters and stick to SQL that both understand.
"""
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

# Party -> the colour its votes are counted under.
PARTIES = {"left": "blue", "moderate": "purple", "conservative": "red"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            {identity},
    username      TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    party         TEXT NOT NULL CHECK (party IN ('left', 'moderate', 'conservative')),
    created_at    TEXT NOT NULL,
    is_moderator  INTEGER NOT NULL DEFAULT 0,  -- set by make_moderator.py
    recovery_hash TEXT                         -- of the code that resets the password; NULL until the account has one
);
CREATE UNIQUE INDEX IF NOT EXISTS users_name ON users (lower(username));

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    expires_at BIGINT NOT NULL
);

-- Recent sign-ups per address, kept for one day. The address is stored only as a keyed hash.
CREATE TABLE IF NOT EXISTS signups (
    address_hash TEXT NOT NULL,
    created_at   BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS signups_address ON signups (address_hash, created_at);

-- Browsers that made an account or logged in to one. Each can make one account. Deleting the
-- account frees them, except that a suspension keeps them blocked until it would have ended.
CREATE TABLE IF NOT EXISTS devices (
    token_hash    TEXT PRIMARY KEY,
    user_id       INTEGER REFERENCES users (id) ON DELETE CASCADE,
    blocked_until TEXT
);
CREATE INDEX IF NOT EXISTS devices_user ON devices (user_id);

CREATE TABLE IF NOT EXISTS bills (
    id                 {identity},
    congress           INTEGER NOT NULL,
    type               TEXT NOT NULL,
    number             INTEGER NOT NULL,
    title              TEXT NOT NULL,
    latest_action      TEXT,
    latest_action_date TEXT,
    policy_area        TEXT,                  -- official category, known once the bill is opened
    status             TEXT,                  -- JSON from bill_status.from_actions; NULL until checked, or after a new action
    updated_at         TEXT NOT NULL,
    UNIQUE (congress, type, number)
);

CREATE TABLE IF NOT EXISTS bill_versions (
    id         TEXT PRIMARY KEY,              -- Congress.gov file name, e.g. BILLS-119hr1enr
    bill_id    INTEGER NOT NULL REFERENCES bills (id),
    name       TEXT,
    date       TEXT,
    source_url TEXT,
    text       TEXT,                          -- NULL until someone opens this version
    sort_order INTEGER                        -- 0 is the newest; NULL if Congress.gov does not list it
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
    color        TEXT NOT NULL CHECK (color IN ('red', 'blue')),  -- no longer used: highlights have one neutral colour
    note         TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'hidden')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    sources      TEXT NOT NULL DEFAULT '[]',  -- JSON list of objects with a url and a title
    locked       INTEGER NOT NULL DEFAULT 0,  -- 1 when the author has closed the replies
    published_at TEXT,                        -- when it first became public
    edited_at    TEXT,                        -- the last change to its words or sources since then
    CHECK (end_offset > start_offset)
);
CREATE INDEX IF NOT EXISTS annotations_version ON annotations (version_id, start_offset);

CREATE TABLE IF NOT EXISTS comments (
    id            {identity},
    annotation_id TEXT NOT NULL REFERENCES annotations (id) ON DELETE CASCADE,
    user_id       INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    speaker       INTEGER NOT NULL,           -- 0 is the note's author, others are "Reader 1", "Reader 2"...
    text          TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    edited_at     TEXT,
    hidden        INTEGER NOT NULL DEFAULT 0  -- 1 when a moderator has hidden it
);
CREATE INDEX IF NOT EXISTS comments_annotation ON comments (annotation_id, id);
CREATE INDEX IF NOT EXISTS comments_user ON comments (user_id, created_at);

-- The inbox. A note's author gets one row per reply and at most one for its upvotes. Whoever
-- wrote a note or comment also gets a row when a moderator hides or restores it.
CREATE TABLE IF NOT EXISTS notifications (
    id            {identity},
    user_id       INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    annotation_id TEXT NOT NULL REFERENCES annotations (id) ON DELETE CASCADE,
    comment_id    INTEGER REFERENCES comments (id) ON DELETE CASCADE,  -- NULL for upvotes
    created_at    TEXT NOT NULL,
    is_read       INTEGER NOT NULL DEFAULT 0,
    kind          TEXT                         -- 'hidden' or 'restored' by a moderator; NULL for replies and upvotes
);
CREATE INDEX IF NOT EXISTS notifications_user ON notifications (user_id, id);
CREATE INDEX IF NOT EXISTS notifications_annotation ON notifications (annotation_id);
CREATE INDEX IF NOT EXISTS notifications_comment ON notifications (comment_id);

CREATE TABLE IF NOT EXISTS reports (
    id            {identity},
    annotation_id TEXT NOT NULL REFERENCES annotations (id) ON DELETE CASCADE,
    comment_id    INTEGER REFERENCES comments (id) ON DELETE CASCADE,  -- NULL when the note itself is reported
    reporter_id   INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    reason        TEXT NOT NULL,
    details       TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    decision      TEXT CHECK (decision IN ('hide', 'keep')),  -- NULL while it waits for a moderator
    decided_at    TEXT,
    decided_by    INTEGER REFERENCES users (id) ON DELETE SET NULL
);
-- One report per person for each note and each comment.
CREATE UNIQUE INDEX IF NOT EXISTS reports_note ON reports (annotation_id, reporter_id) WHERE comment_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS reports_comment ON reports (comment_id, reporter_id) WHERE comment_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS reports_annotation ON reports (annotation_id);
CREATE INDEX IF NOT EXISTS reports_reporter ON reports (reporter_id, created_at);

-- One row for each note or comment that moderators have hidden. Like votes, they outlive what
-- they are about, so nobody can clear their record by deleting it. Restoring it removes the row.
CREATE TABLE IF NOT EXISTS strikes (
    id            {identity},
    user_id       INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    annotation_id TEXT NOT NULL,
    comment_id    INTEGER,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS strikes_user ON strikes (user_id);

CREATE TABLE IF NOT EXISTS suspensions (
    id            {identity},
    user_id       INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    annotation_id TEXT NOT NULL,              -- what led to it; may be deleted by now
    comment_id    INTEGER,
    created_at    TEXT NOT NULL,
    created_by    INTEGER REFERENCES users (id) ON DELETE SET NULL,
    ends_at       TEXT NOT NULL,              -- the year 9999 when it has no end
    lifted_at     TEXT                        -- set when a moderator ends or replaces it early
);
CREATE INDEX IF NOT EXISTS suspensions_user ON suspensions (user_id);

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
CREATE INDEX IF NOT EXISTS votes_voter ON votes (voter_id);
"""

DAY = 86400
NOTES_PER_ACCOUNT = 2000
COMMENTS_PER_WINDOW = 20  # per person
COMMENT_WINDOW = 600  # seconds
REPORTS_PER_DAY = 30  # per person
DEVICE_USED = "This browser already has an account. Log in instead."
NO_END = "9999-12-31T00:00:00.000Z"
Errors = (sqlite3.Error,)  # what callers should catch; init() adds PostgreSQL's
_pool = None


class TooManySignups(Exception):
    pass


class Refused(Exception):
    """The request breaks a rule. The message is shown to the user."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class _Postgres:
    """Gives a PostgreSQL connection the two methods the queries use."""

    def __init__(self, connection):
        self.connection = connection

    @staticmethod
    def _sql(sql):
        return re.sub(r":([a-z_][a-z0-9_]*)", r"%(\1)s", sql)

    def execute(self, sql, params=None):
        return self.connection.execute(self._sql(sql) if params else sql, params)

    def executemany(self, sql, rows):
        self.connection.cursor().executemany(self._sql(sql), rows)


@contextmanager
def connect():
    """One transaction: commits on success and rolls back on error."""
    if _pool:
        with _pool.connection() as connection:
            yield _Postgres(connection)
        return
    path = os.environ.get("DB_PATH") or Path(__file__).resolve().parent / "speculus.db"
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def init():
    global _pool, Errors
    url = os.environ.get("DATABASE_URL")
    if not url:
        with connect() as c:
            c.execute("PRAGMA journal_mode = WAL")
            c.executescript(SCHEMA.format(identity="INTEGER PRIMARY KEY"))
            # Files made by earlier versions can lack these columns.
            for table, column in (("annotations", "user_id INTEGER REFERENCES users (id)"), ("bills", "policy_area TEXT"),
                                  ("bills", "status TEXT"),
                                  ("bill_versions", "sort_order INTEGER"),
                                  ("annotations", "sources TEXT NOT NULL DEFAULT '[]'"),
                                  ("annotations", "locked INTEGER NOT NULL DEFAULT 0"),
                                  ("annotations", "published_at TEXT"), ("annotations", "edited_at TEXT"),
                                  ("users", "is_moderator INTEGER NOT NULL DEFAULT 0"), ("users", "recovery_hash TEXT"),
                                  ("comments", "hidden INTEGER NOT NULL DEFAULT 0"), ("notifications", "kind TEXT")):
                if column.split()[0] not in [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
            c.execute("CREATE INDEX IF NOT EXISTS annotations_user ON annotations (user_id)")
        return
    try:
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
    except ImportError:
        raise SystemExit("DATABASE_URL is set, but the PostgreSQL driver is missing. Start the server with "
                         ".venv/bin/python, or see requirements.txt.")
    Errors = (sqlite3.Error, psycopg.Error)
    # Neon sleeps when idle and drops its connections, so check each one before using it.
    # Its connection pooler does not keep prepared statements, so do not make any.
    _pool = ConnectionPool(url, min_size=0, max_size=5, max_idle=120, timeout=30, open=True,
                           check=ConnectionPool.check_connection,
                           kwargs={"row_factory": dict_row, "prepare_threshold": None})
    with connect() as c:
        c.execute("SELECT pg_advisory_xact_lock(1)")  # during a deploy, two servers can start at once
        c.execute(SCHEMA.format(identity="INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"))
        c.execute("ALTER TABLE bill_versions ADD COLUMN IF NOT EXISTS sort_order INTEGER")  # for older databases
        c.execute("ALTER TABLE bills ADD COLUMN IF NOT EXISTS status TEXT")
        c.execute("ALTER TABLE annotations ADD COLUMN IF NOT EXISTS sources TEXT NOT NULL DEFAULT '[]'")
        c.execute("ALTER TABLE annotations ADD COLUMN IF NOT EXISTS locked INTEGER NOT NULL DEFAULT 0")
        c.execute("ALTER TABLE annotations ADD COLUMN IF NOT EXISTS published_at TEXT")
        c.execute("ALTER TABLE annotations ADD COLUMN IF NOT EXISTS edited_at TEXT")
        c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_moderator INTEGER NOT NULL DEFAULT 0")
        c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS recovery_hash TEXT")
        c.execute("ALTER TABLE comments ADD COLUMN IF NOT EXISTS hidden INTEGER NOT NULL DEFAULT 0")
        c.execute("ALTER TABLE notifications ADD COLUMN IF NOT EXISTS kind TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS annotations_user ON annotations (user_id)")


def signups_today(address_hash):
    with connect() as c:
        return c.execute("SELECT count(*) AS n FROM signups WHERE address_hash = :address AND created_at > :since",
                         {"address": address_hash, "since": int(time.time()) - DAY}).fetchone()["n"]


def _claim_device(c, device_hash, user_id):
    """Ties a browser to an account. False if it already belongs to one."""
    return c.execute("INSERT INTO devices (token_hash, user_id) VALUES (:device, :user) ON CONFLICT DO NOTHING",
                     {"device": device_hash, "user": user_id}).rowcount > 0


def remember_device(device_hash, user_id):
    with connect() as c:
        _claim_device(c, device_hash, user_id)


def check_device(device_hash):
    """Raises Refused if this browser cannot make an account."""
    with connect() as c:
        c.execute("DELETE FROM devices WHERE token_hash = :device AND blocked_until <= :now",
                  {"device": device_hash, "now": now()})
        found = c.execute("SELECT user_id FROM devices WHERE token_hash = :device", {"device": device_hash}).fetchone()
    if found and found["user_id"]:
        raise Refused(DEVICE_USED)
    if found:
        raise Refused("This browser can't make a new account, because its last one was suspended.")


def create_user(username, password_hash, recovery_hash, party, device_hash, address_hash=None, daily_limit=0):
    """Returns the new user's id, or None if the name is taken. Call check_device first.

    With an address_hash, raises TooManySignups once daily_limit accounts were made from it.
    """
    with connect() as c:
        if address_hash:
            if _pool:  # one at a time per address, so parallel requests cannot slip past the limit
                c.execute("SELECT pg_advisory_xact_lock(hashtext(:address))", {"address": address_hash})
            since = int(time.time()) - DAY
            c.execute("DELETE FROM signups WHERE created_at <= :since", {"since": since})
            if c.execute("SELECT count(*) AS n FROM signups WHERE address_hash = :address",
                         {"address": address_hash}).fetchone()["n"] >= daily_limit:
                raise TooManySignups
        row = c.execute("""INSERT INTO users (username, password_hash, recovery_hash, party, created_at)
                           VALUES (:username, :password_hash, :recovery_hash, :party, :now)
                           ON CONFLICT DO NOTHING RETURNING id""",
                        {"username": username, "password_hash": password_hash, "recovery_hash": recovery_hash,
                         "party": party, "now": now()}).fetchone()
        if row is None:
            return None
        if not _claim_device(c, device_hash, row["id"]):  # two sign-ups at once; this undoes the second
            raise Refused(DEVICE_USED)
        if address_hash:
            c.execute("INSERT INTO signups (address_hash, created_at) VALUES (:address, :now)",
                      {"address": address_hash, "now": int(time.time())})
        # Notes made before accounts existed go to the first person to sign up.
        if c.execute("SELECT count(*) AS n FROM users").fetchone()["n"] == 1:
            c.execute("UPDATE annotations SET user_id = :id WHERE user_id IS NULL", {"id": row["id"]})
        return row["id"]


def delete_user(user_id):
    """Removes the account and everything tied to it: notes, replies, sessions, votes cast and votes received."""
    with connect() as c:
        end = _suspended_until(c, user_id)
        if end:
            c.execute("UPDATE devices SET user_id = NULL, blocked_until = :end WHERE user_id = :id", {"end": end, "id": user_id})
        c.execute("DELETE FROM annotations WHERE user_id = :id", {"id": user_id})
        c.execute("DELETE FROM users WHERE id = :id", {"id": user_id})  # sessions, votes, replies and notifications follow


def find_login(username):
    with connect() as c:
        return c.execute("SELECT id, password_hash FROM users WHERE lower(username) = lower(:username)",
                         {"username": username}).fetchone()


def set_recovery(user_id, recovery_hash):
    """Gives the account a new recovery code, which replaces the old one."""
    with connect() as c:
        c.execute("UPDATE users SET recovery_hash = :new WHERE id = :id", {"new": recovery_hash, "id": user_id})


def can_recover(username, recovery_hash):
    with connect() as c:
        return c.execute("SELECT id FROM users WHERE lower(username) = lower(:username) AND recovery_hash = :code",
                         {"username": username, "code": recovery_hash}).fetchone() is not None


def reset_password(username, recovery_hash, password_hash, new_recovery_hash):
    """Uses up a recovery code and logs the account out everywhere. Returns the user's id, or None if the code is wrong."""
    with connect() as c:
        # One statement, so that two requests at once cannot both use the code.
        row = c.execute("""UPDATE users SET password_hash = :password, recovery_hash = :new
                           WHERE lower(username) = lower(:username) AND recovery_hash = :code RETURNING id""",
                        {"password": password_hash, "new": new_recovery_hash, "username": username,
                         "code": recovery_hash}).fetchone()
        if row is None:
            return None
        c.execute("DELETE FROM sessions WHERE user_id = :id", {"id": row["id"]})
        return row["id"]


def create_session(token_hash, user_id, days):
    with connect() as c:
        c.execute("DELETE FROM sessions WHERE expires_at <= :now", {"now": int(time.time())})
        c.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (:token, :user_id, :expires)",
                  {"token": token_hash, "user_id": user_id, "expires": int(time.time()) + days * DAY})


def delete_session(token_hash):
    with connect() as c:
        c.execute("DELETE FROM sessions WHERE token_hash = :token", {"token": token_hash})


def session_user(token_hash):
    with connect() as c:
        return c.execute("""SELECT u.id, u.username, u.party, u.is_moderator, u.recovery_hash IS NOT NULL AS has_recovery
                            FROM sessions s JOIN users u ON u.id = s.user_id
                            WHERE s.token_hash = :token AND s.expires_at > :now""",
                         {"token": token_hash, "now": int(time.time())}).fetchone()


def _suspended_until(c, user_id):
    return c.execute("""SELECT MAX(ends_at) AS t FROM suspensions
                        WHERE user_id = :user AND lifted_at IS NULL AND ends_at > :now""",
                     {"user": user_id, "now": now()}).fetchone()["t"]


def suspended_until(user_id):
    """When the account's suspension ends, or None if it is not suspended."""
    with connect() as c:
        return _suspended_until(c, user_id)


def _check_active(c, user_id):
    """Suspended people can read, keep private notes and delete things, but nothing that others see."""
    end = _suspended_until(c, user_id)
    if end:
        raise Refused("Your account is suspended " + ("until a moderator lifts it." if end == NO_END else f"until {end[:10]}."))


def _score(c, author_id):
    score = dict.fromkeys(PARTIES.values(), 0)
    for row in c.execute("""SELECT u.party, SUM(v.value) AS total FROM votes v JOIN users u ON u.id = v.voter_id
                            WHERE v.author_id = :author GROUP BY u.party""", {"author": author_id}):
        score[PARTIES[row["party"]]] = row["total"]
    return score


def score(author_id):
    """Trust score: votes for minus votes against, counted separately for each party's voters."""
    with connect() as c:
        return _score(c, author_id)


def vote(annotation_id, voter_id, value):
    """Sets a vote (1, -1, or 0 to withdraw). Returns the author's new score, or None if not allowed."""
    ids = {"note": annotation_id, "voter": voter_id}
    with connect() as c:
        _check_active(c, voter_id)
        note = c.execute("""SELECT user_id FROM annotations
                            WHERE id = :note AND status = 'published' AND user_id <> :voter""", ids).fetchone()
        if not note:
            return None
        before = c.execute("SELECT value FROM votes WHERE annotation_id = :note AND voter_id = :voter", ids).fetchone()
        if value:
            c.execute("""INSERT INTO votes (annotation_id, voter_id, author_id, value)
                         VALUES (:note, :voter, :author, :value) ON CONFLICT (annotation_id, voter_id)
                         DO UPDATE SET value = excluded.value, author_id = excluded.author_id""",
                      {**ids, "author": note["user_id"], "value": value})
        else:
            c.execute("DELETE FROM votes WHERE annotation_id = :note AND voter_id = :voter", ids)
        if value == 1 and not (before and before["value"] == 1):
            c.execute("DELETE FROM notifications WHERE annotation_id = :note AND comment_id IS NULL AND kind IS NULL", ids)
            _notify(c, note["user_id"], annotation_id)
        return _score(c, note["user_id"])


def save_bills(bills):
    rows = [{"congress": int(b["congress"]), "type": b["type"], "number": int(b["number"]), "title": b["title"],
             "action": b["action"].get("text"), "action_date": b["action"].get("actionDate"), "now": now()}
            for b in bills]
    rows.sort(key=lambda r: (r["congress"], r["type"], r["number"]))  # a fixed order prevents deadlocks
    with connect() as c:
        c.executemany("""
            INSERT INTO bills (congress, type, number, title, latest_action, latest_action_date, updated_at)
            VALUES (:congress, :type, :number, :title, :action, :action_date, :now)
            ON CONFLICT (congress, type, number) DO UPDATE SET
                title = excluded.title, latest_action = excluded.latest_action,
                latest_action_date = excluded.latest_action_date, updated_at = excluded.updated_at,
                status = CASE WHEN COALESCE(bills.latest_action, '') = COALESCE(excluded.latest_action, '')
                    AND COALESCE(bills.latest_action_date, '') = COALESCE(excluded.latest_action_date, '')
                    THEN bills.status END""", rows)


def find_bills(words, limit):
    """Saved bills with every word in their title, newest first. Words must be letters and digits only."""
    where = " AND ".join(f"lower(title) LIKE :w{i}" for i in range(len(words)))
    with connect() as c:
        rows = c.execute(f"""SELECT congress, type, number, title, latest_action, latest_action_date FROM bills
                             WHERE {where} ORDER BY latest_action_date DESC LIMIT :limit""",
                         {**{f"w{i}": f"%{word}%" for i, word in enumerate(words)}, "limit": limit}).fetchall()
    return [_listed(r) for r in rows]


def _listed(r):
    return {"congress": r["congress"], "type": r["type"], "number": r["number"], "title": r["title"],
            "action": {"text": r["latest_action"], "actionDate": r["latest_action_date"]}}


def saved_bills(congress, bill_type=""):
    """Every saved bill of one Congress, and of one type if given, newest action first."""
    with connect() as c:
        rows = c.execute("""SELECT congress, type, number, title, latest_action, latest_action_date FROM bills
                            WHERE congress = :congress AND (:type = '' OR type = :type)
                            ORDER BY COALESCE(latest_action_date, '') DESC, id""",
                         {"congress": int(congress), "type": bill_type}).fetchall()
    return [_listed(r) for r in rows]


def saved_statuses(bills):
    """{(congress, type, number): status} for those of the bills whose full history has been checked."""
    numbers = sorted({int(b["number"]) for b in bills})
    if not numbers:
        return {}
    names = ", ".join(f":n{i}" for i in range(len(numbers)))
    with connect() as c:
        rows = c.execute(f"""SELECT congress, type, number, status FROM bills
                             WHERE status IS NOT NULL AND number IN ({names})""",
                         {f"n{i}": number for i, number in enumerate(numbers)}).fetchall()
    return {(r["congress"], r["type"], r["number"]): json.loads(r["status"]) for r in rows}


def save_status(congress, bill_type, number, status):
    """Does nothing if the bill itself is not saved."""
    with connect() as c:
        c.execute("UPDATE bills SET status = :status WHERE congress = :congress AND type = :type AND number = :number",
                  {**_bill(congress, bill_type, number), "status": json.dumps(status)})


def _bill(congress, bill_type, number):
    return {"congress": int(congress), "type": bill_type, "number": int(number)}


def policy_areas(congress):
    """{(type, number): official category} for the bills of one Congress where it is known."""
    with connect() as c:
        return {(r["type"], r["number"]): r["policy_area"] for r in c.execute(
            "SELECT type, number, policy_area FROM bills WHERE congress = :congress AND policy_area IS NOT NULL",
            {"congress": int(congress)})}


def _bill_id(c, congress, bill_type, number):
    return c.execute("SELECT id FROM bills WHERE congress = :congress AND type = :type AND number = :number",
                     _bill(congress, bill_type, number)).fetchone()["id"]


def save_document(congress, bill_type, number, title, action, policy_area, versions, version_id=None, text=None):
    """Saves what Congress.gov says about a bill, with its versions newest first, and one version's text."""
    with connect() as c:
        # This also locks the bill's row, so two saves of the same bill take turns.
        bill_id = c.execute("""
            INSERT INTO bills (congress, type, number, title, latest_action, latest_action_date, policy_area, updated_at)
            VALUES (:congress, :type, :number, :title, :action, :action_date, :policy_area, :now)
            ON CONFLICT (congress, type, number) DO UPDATE SET
                title = excluded.title, latest_action = excluded.latest_action,
                latest_action_date = excluded.latest_action_date, updated_at = excluded.updated_at,
                policy_area = COALESCE(excluded.policy_area, bills.policy_area),
                status = CASE WHEN COALESCE(bills.latest_action, '') = COALESCE(excluded.latest_action, '')
                    AND COALESCE(bills.latest_action_date, '') = COALESCE(excluded.latest_action_date, '')
                    THEN bills.status END
            RETURNING id""",
                            {**_bill(congress, bill_type, number), "title": title, "action": action.get("text"),
                             "action_date": action.get("actionDate"), "policy_area": policy_area, "now": now()}
                            ).fetchone()["id"]
        c.execute("UPDATE bill_versions SET sort_order = NULL WHERE bill_id = :id", {"id": bill_id})
        c.executemany("""
            INSERT INTO bill_versions (id, bill_id, name, date, source_url, sort_order)
            VALUES (:id, :bill_id, :name, :date, :url, :sort_order)
            ON CONFLICT (id) DO UPDATE SET bill_id = excluded.bill_id, name = excluded.name, date = excluded.date,
                source_url = excluded.source_url, sort_order = excluded.sort_order""",
                      [{"id": v["id"], "bill_id": bill_id, "name": v["name"], "date": v["date"], "url": v["url"],
                        "sort_order": i} for i, v in enumerate(versions)])
        if text is not None:
            c.execute("UPDATE bill_versions SET text = :text WHERE id = :id", {"text": text, "id": version_id})


def saved_document(congress, bill_type, number, wanted=None):
    """(title, versions newest first, current version, its text), or None if that text is not saved yet.

    The current version is the wanted one, or else the newest.
    """
    with connect() as c:
        # Versions without a sort_order can come from a visitor's note, so do not trust them.
        rows = c.execute("""
            SELECT b.title, v.id, v.name, v.date, v.source_url AS url,
                CASE WHEN v.id = :wanted OR (:wanted = '' AND v.sort_order = 0) THEN v.text END AS text
            FROM bills b JOIN bill_versions v ON v.bill_id = b.id
            WHERE b.congress = :congress AND b.type = :type AND b.number = :number AND v.sort_order IS NOT NULL
            ORDER BY v.sort_order""", {**_bill(congress, bill_type, number), "wanted": wanted or ""}).fetchall()
    versions = [{k: r[k] for k in ("id", "name", "date", "url")} for r in rows]
    for row, version in zip(rows, versions):
        if row["text"] is not None:
            return row["title"], versions, version, row["text"]
    return None


def readable_bills(limit):
    """(congress, type, number) of the bills whose newest text is saved, newest action first."""
    with connect() as c:
        rows = c.execute("""SELECT b.congress, b.type, b.number FROM bills b JOIN bill_versions v ON v.bill_id = b.id
                            WHERE v.sort_order = 0 AND v.text IS NOT NULL
                            ORDER BY COALESCE(b.latest_action_date, '') DESC, b.id LIMIT :limit""",
                         {"limit": limit}).fetchall()
    return [(r["congress"], r["type"], r["number"]) for r in rows]


def get_text(version_id):
    with connect() as c:
        row = c.execute("SELECT text FROM bill_versions WHERE id = :id", {"id": version_id}).fetchone()
        return row and row["text"]


_ANNOTATIONS = """
    SELECT a.*, b.congress, b.type, b.number, b.title,
        """ + "".join(f"""(SELECT count(*) FROM votes x JOIN users u ON u.id = x.voter_id
            WHERE x.annotation_id = a.id AND x.value = 1 AND u.party = '{party}') AS up_{color},
        """ for party, color in PARTIES.items()) + """
        (SELECT COALESCE(SUM(value), 0) FROM votes WHERE annotation_id = a.id) AS votes,
        (SELECT count(*) FROM comments WHERE annotation_id = a.id) AS comments
    FROM annotations a
    JOIN bill_versions v ON v.id = a.version_id
    JOIN bills b ON b.id = v.bill_id """


def _annotation(r):
    return {
        "id": r["id"],
        "doc": {"congress": str(r["congress"]), "type": r["type"], "number": str(r["number"]), "title": r["title"]},
        "version": r["version_id"], "start": r["start_offset"], "end": r["end_offset"],
        "quote": r["quote"], "note": r["note"],
        "status": r["status"], "createdAt": r["created_at"],
        "sources": json.loads(r["sources"]), "locked": bool(r["locked"]), "editedAt": r["edited_at"],
        "votes": r["votes"], "comments": r["comments"],
        "upvotes": {color: r[f"up_{color}"] for color in PARTIES.values()},
    }


def own_annotations(user_id):
    with connect() as c:
        return [_annotation(r) for r in c.execute(_ANNOTATIONS + "WHERE a.user_id = :id ORDER BY a.created_at",
                                                  {"id": user_id})]


def public_annotations(version_id, viewer_id):
    """Other people's published notes. Of the author, only the trust score may leave this function."""
    viewer = {"viewer": viewer_id or 0}  # no user has id 0
    with connect() as c:
        rows = c.execute(_ANNOTATIONS + """WHERE a.version_id = :version AND a.status = 'published'
                                           AND a.user_id <> :viewer ORDER BY a.start_offset""",
                         {**viewer, "version": version_id}).fetchall()
        scores = {author: _score(c, author) for author in {r["user_id"] for r in rows}}
        votes = {r["annotation_id"]: r["value"] for r in c.execute(
            "SELECT annotation_id, value FROM votes WHERE voter_id = :viewer", viewer)}
        reported = {r["annotation_id"] for r in c.execute(
            "SELECT annotation_id FROM reports WHERE reporter_id = :viewer AND comment_id IS NULL", viewer)}
        return [{**_annotation(r), "score": scores[r["user_id"]], "myVote": votes.get(r["id"], 0),
                 "reported": r["id"] in reported} for r in rows]


def _check_new(c, a, user_id):
    # Only texts that this server downloaded itself count, so nobody can make up bills.
    if not c.execute("""SELECT 1 FROM bill_versions v JOIN bills b ON b.id = v.bill_id
                        WHERE v.id = :version AND v.text IS NOT NULL
                            AND b.congress = :congress AND b.type = :type AND b.number = :number""",
                     {"version": a["version"], **_bill(a["doc"]["congress"], a["doc"]["type"], a["doc"]["number"])}).fetchone():
        raise Refused("Open this bill before adding notes to it.")
    # Votes and strikes outlive a note, so a new note must not take over the id of one that had them.
    if c.execute("""SELECT 1 FROM votes WHERE annotation_id = :id
                    UNION ALL SELECT 1 FROM strikes WHERE annotation_id = :id LIMIT 1""", {"id": a["id"]}).fetchone():
        raise Refused("This note was deleted. Make a new highlight instead.")
    if c.execute("SELECT count(*) AS n FROM annotations WHERE user_id = :user",
                 {"user": user_id}).fetchone()["n"] >= NOTES_PER_ACCOUNT:
        raise Refused(f"An account can have up to {NOTES_PER_ACCOUNT:,} notes. Delete some first.")


def save_annotation(a, user_id):
    """Creates the annotation, or updates what its author may change.

    Returns when it was last edited, as {"editedAt": time or None}, or None if it is someone else's.
    Only changes to the words or sources count, and only once the note has been public. Making it
    private first does not hide an edit.

    Raises Refused for a public note without a source. Notes published before sources were
    required stay public, but their words cannot change until they have one.
    """
    time_now = now()
    with connect() as c:
        saved = c.execute("SELECT user_id, status, note, sources FROM annotations WHERE id = :id", {"id": a["id"]}).fetchone()
        if not saved:
            _check_new(c, a, user_id)
        if a["status"] == "published":
            if not (saved and saved["user_id"] == user_id and saved["status"] == "published"
                    and saved["sources"] == json.dumps(a["sources"]) and saved["note"] == a["note"]):
                _check_active(c, user_id)
                if not a["sources"]:
                    raise Refused("Public notes need at least one source.")
        row = c.execute("""
            INSERT INTO annotations (id, user_id, status, version_id, start_offset, end_offset, quote, color, note,
                                     sources, locked, published_at, created_at, updated_at)
            VALUES (:id, :user_id, :status, :version, :start, :end, :quote, 'blue', :note,
                    :sources, :locked, :published, :created, :now)
            ON CONFLICT (id) DO UPDATE SET note = excluded.note,
                sources = excluded.sources, locked = excluded.locked,
                status = CASE annotations.status WHEN 'hidden' THEN 'hidden' ELSE excluded.status END,
                published_at = COALESCE(annotations.published_at, excluded.published_at),
                edited_at = CASE WHEN (annotations.published_at IS NOT NULL OR annotations.status = 'published')
                                  AND (annotations.note <> excluded.note OR annotations.sources <> excluded.sources)
                                 THEN excluded.updated_at ELSE annotations.edited_at END,
                updated_at = excluded.updated_at
            WHERE annotations.user_id = excluded.user_id
            RETURNING edited_at""",
                         {"user_id": user_id, "sources": json.dumps(a["sources"]), "locked": int(a["locked"]), "created": a["createdAt"], "now": time_now,
                          "published": time_now if a["status"] == "published" else None,
                          **{k: a[k] for k in ("id", "status", "version", "start", "end", "quote", "note")}}
                         ).fetchone()
        return row and {"editedAt": row["edited_at"]}


def delete_annotation(annotation_id, user_id):
    with connect() as c:
        c.execute("DELETE FROM annotations WHERE id = :id AND user_id = :user_id",
                  {"id": annotation_id, "user_id": user_id})


# ---------- Replies ----------

def comments(annotation_id, viewer_id):
    """The replies to a public note, or to the viewer's own. None if the viewer may not see them.

    Like public_annotations, this must not say who anyone is: only a number within this note.
    Only the writer still gets the text of a comment that a moderator has hidden.
    """
    with connect() as c:
        note = c.execute("SELECT user_id, status, locked FROM annotations WHERE id = :id", {"id": annotation_id}).fetchone()
        if not note or (note["status"] != "published" and note["user_id"] != viewer_id):
            return None
        rows = c.execute("SELECT * FROM comments WHERE annotation_id = :id ORDER BY id", {"id": annotation_id}).fetchall()
        reported = {r["comment_id"] for r in c.execute(
            "SELECT comment_id FROM reports WHERE annotation_id = :id AND reporter_id = :viewer AND comment_id IS NOT NULL",
            {"id": annotation_id, "viewer": viewer_id or 0})}
        return {"locked": bool(note["locked"]), "comments": [
            {"id": r["id"], "speaker": r["speaker"], "mine": r["user_id"] == viewer_id,
             "text": "" if r["hidden"] and r["user_id"] != viewer_id else r["text"],
             "hidden": bool(r["hidden"]), "reported": r["id"] in reported, "createdAt": r["created_at"], "editedAt": r["edited_at"]} for r in rows]}


def _open_note(c, annotation_id):
    """The author's id, if the note is public and takes replies. Also locks the row, so replies take turns."""
    note = c.execute("""UPDATE annotations SET locked = locked
                        WHERE id = :id AND status = 'published' AND user_id IS NOT NULL
                        RETURNING user_id, locked""", {"id": annotation_id}).fetchone()
    if not note:
        raise Refused("This note is no longer public.")
    if note["locked"]:
        raise Refused("The author has locked the comments on this note.")
    return note["user_id"]


def add_comment(annotation_id, user_id, text):
    ids = {"note": annotation_id, "user": user_id}
    with connect() as c:
        _check_active(c, user_id)
        author = _open_note(c, annotation_id)
        since = datetime.fromtimestamp(time.time() - COMMENT_WINDOW, timezone.utc).isoformat(timespec="milliseconds")
        if c.execute("SELECT count(*) AS n FROM comments WHERE user_id = :user AND created_at > :since",
                     {"user": user_id, "since": since}).fetchone()["n"] >= COMMENTS_PER_WINDOW:
            raise Refused("You are commenting very quickly. Wait a few minutes and try again.")
        speaker = 0
        if user_id != author:
            # Numbers are saved, so "Reader 2" stays the same person when others delete their replies.
            speaker = c.execute("""SELECT COALESCE(
                    (SELECT MIN(speaker) FROM comments WHERE annotation_id = :note AND user_id = :user),
                    (SELECT MAX(speaker) + 1 FROM comments WHERE annotation_id = :note), 1) AS n""", ids).fetchone()["n"]
        comment = c.execute("""INSERT INTO comments (annotation_id, user_id, speaker, text, created_at)
                               VALUES (:note, :user, :speaker, :text, :now) RETURNING id""",
                            {**ids, "speaker": speaker, "text": text, "now": now()}).fetchone()
        if user_id != author:
            _notify(c, author, annotation_id, comment["id"])


def edit_comment(annotation_id, comment_id, user_id, text):
    """Only the writer can change a reply. False if it is not theirs."""
    with connect() as c:
        _check_active(c, user_id)
        _open_note(c, annotation_id)
        return c.execute("""UPDATE comments SET text = :text, edited_at = :now
                            WHERE id = :id AND annotation_id = :note AND user_id = :user AND hidden = 0""",
                         {"text": text, "now": now(), "id": comment_id, "note": annotation_id, "user": user_id}).rowcount > 0


def delete_comment(annotation_id, comment_id, user_id):
    """The writer and the note's author can delete a reply, even when replies are locked."""
    with connect() as c:
        return c.execute("""DELETE FROM comments WHERE id = :id AND annotation_id = :note AND (user_id = :user
                            OR EXISTS (SELECT 1 FROM annotations WHERE id = :note AND user_id = :user))""",
                         {"id": comment_id, "note": annotation_id, "user": user_id}).rowcount > 0


# ---------- Inbox ----------

def _notify(c, user_id, annotation_id, comment_id=None, kind=None):
    c.execute("""INSERT INTO notifications (user_id, annotation_id, comment_id, kind, created_at)
                 VALUES (:user, :note, :comment, :kind, :now)""",
              {"user": user_id, "note": annotation_id, "comment": comment_id, "kind": kind, "now": now()})


def inbox(user_id):
    """The newest notifications and the number unread. They never say who voted or replied."""
    upvotes = "(SELECT count(*) FROM votes WHERE annotation_id = n.annotation_id AND value = 1)"
    # Upvotes can be withdrawn, and replies hidden, after the notification was made.
    mine = f"""n.user_id = :user AND (n.kind IS NOT NULL
               OR (n.comment_id IS NULL AND {upvotes} > 0)
               OR EXISTS (SELECT 1 FROM comments WHERE id = n.comment_id AND hidden = 0))"""
    with connect() as c:
        rows = c.execute(f"""
            SELECT n.id, n.created_at, n.is_read, n.annotation_id, n.comment_id, n.kind, {upvotes} AS upvotes,
                   m.text, m.speaker, a.version_id, a.quote, b.congress, b.type, b.number, b.title
            FROM notifications n
            JOIN annotations a ON a.id = n.annotation_id
            JOIN bill_versions v ON v.id = a.version_id
            JOIN bills b ON b.id = v.bill_id
            LEFT JOIN comments m ON m.id = n.comment_id
            WHERE {mine} ORDER BY n.id DESC LIMIT 50""", {"user": user_id}).fetchall()
        unread = c.execute(f"SELECT count(*) AS n FROM notifications n WHERE {mine} AND n.is_read = 0",
                           {"user": user_id}).fetchone()["n"]
    return {"unread": unread, "items": [{
        "id": r["id"], "createdAt": r["created_at"], "read": bool(r["is_read"]),
        "kind": r["kind"] or ("upvotes" if r["comment_id"] is None else "reply"),
        "about": "note" if r["comment_id"] is None else "comment",
        "upvotes": r["upvotes"], "speaker": r["speaker"], "text": r["text"] and r["text"][:200],
        "annotation": r["annotation_id"], "version": r["version_id"], "quote": r["quote"][:200],
        "doc": {"congress": str(r["congress"]), "type": r["type"], "number": str(r["number"]), "title": r["title"]},
    } for r in rows]}


def mark_read(user_id, last_id, only=False):
    """Marks one notification as read, or every one up to it."""
    with connect() as c:
        c.execute(f"UPDATE notifications SET is_read = 1 WHERE user_id = :user AND id {'=' if only else '<='} :id",
                  {"user": user_id, "id": last_id})


# ---------- Reports and moderation ----------

def report(annotation_id, comment_id, reporter_id, reason, details):
    """Reports a public note, or one comment on it. Reporting the same thing twice changes nothing."""
    ids = {"note": annotation_id, "comment": comment_id, "user": reporter_id}
    with connect() as c:
        _check_active(c, reporter_id)
        if comment_id is None:
            found = c.execute("SELECT user_id FROM annotations WHERE id = :note AND status = 'published'", ids).fetchone()
        else:
            found = c.execute("""SELECT m.user_id FROM comments m JOIN annotations a ON a.id = m.annotation_id
                                 WHERE m.id = :comment AND a.id = :note AND a.status = 'published' AND m.hidden = 0""",
                              ids).fetchone()
        if not found:
            raise Refused("This is no longer public.")
        if found["user_id"] == reporter_id:
            raise Refused("You cannot report yourself. You can delete what you wrote.")
        since = datetime.fromtimestamp(time.time() - DAY, timezone.utc).isoformat(timespec="milliseconds")
        if c.execute("SELECT count(*) AS n FROM reports WHERE reporter_id = :user AND created_at > :since",
                     {"user": reporter_id, "since": since}).fetchone()["n"] >= REPORTS_PER_DAY:
            raise Refused("You have sent many reports today. Try again tomorrow.")
        c.execute("""INSERT INTO reports (annotation_id, comment_id, reporter_id, reason, details, created_at)
                     VALUES (:note, :comment, :user, :reason, :details, :now) ON CONFLICT DO NOTHING""",
                  {**ids, "reason": reason, "details": details, "now": now()})


# Reports that wait for a moderator. What is private or already hidden needs no decision.
_WAITING = """
    FROM reports r
    JOIN annotations a ON a.id = r.annotation_id
    LEFT JOIN comments m ON m.id = r.comment_id
    JOIN bill_versions v ON v.id = a.version_id
    JOIN bills b ON b.id = v.bill_id
    WHERE r.decision IS NULL AND a.status = 'published' AND (r.comment_id IS NULL OR m.hidden = 0) """
_WRITER = "COALESCE(m.user_id, a.user_id)"
_TARGET = f"""
    (SELECT count(*) FROM strikes WHERE user_id = {_WRITER}) AS strikes,
    (SELECT MAX(ends_at) FROM suspensions
     WHERE user_id = {_WRITER} AND lifted_at IS NULL AND ends_at > :now) AS suspended,
    a.id AS annotation_id, a.note, a.sources, a.quote, a.version_id,
    b.congress, b.type, b.number, b.title, m.id AS comment_id, m.text """


def waiting_reports():
    """How many notes and comments wait for a decision."""
    with connect() as c:
        return c.execute(f"SELECT count(*) AS n FROM (SELECT DISTINCT r.annotation_id, r.comment_id {_WAITING}) AS t"
                         ).fetchone()["n"]


def moderation():
    """What moderators see. Like readers, they are not told who wrote or reported anything.

    About a writer they only learn how many of their things were hidden and if they are suspended.
    """
    def target(r):
        return {"annotation": r["annotation_id"], "comment": r["comment_id"], "version": r["version_id"],
                "doc": {"congress": str(r["congress"]), "type": r["type"], "number": str(r["number"]), "title": r["title"]},
                "quote": r["quote"][:300], "note": r["note"], "sources": json.loads(r["sources"]), "text": r["text"],
                "strikes": r["strikes"], "suspendedUntil": r["suspended"], "reports": []}

    time_now = {"now": now()}
    with connect() as c:
        waiting = {}
        for r in c.execute(f"""SELECT r.reason, r.details, r.created_at, {_TARGET} {_WAITING}
                               ORDER BY r.id LIMIT 500""", time_now).fetchall():
            item = waiting.setdefault((r["annotation_id"], r["comment_id"]), target(r))
            item["reports"].append({"reason": r["reason"], "details": r["details"], "createdAt": r["created_at"]})
        joins = "JOIN bill_versions v ON v.id = a.version_id JOIN bills b ON b.id = v.bill_id"
        notes = c.execute(f"""SELECT {_TARGET} FROM annotations a {joins} LEFT JOIN comments m ON m.id IS NULL
                              WHERE a.status = 'hidden' ORDER BY a.updated_at DESC LIMIT 100""", time_now).fetchall()
        comments = c.execute(f"""SELECT {_TARGET} FROM comments m JOIN annotations a ON a.id = m.annotation_id {joins}
                                 WHERE m.hidden = 1 ORDER BY m.id DESC LIMIT 100""", time_now).fetchall()
        suspended = c.execute("""
            SELECT s.id, s.created_at, s.ends_at, s.comment_id, a.note, m.text,
                   (SELECT count(*) FROM strikes WHERE user_id = s.user_id) AS strikes
            FROM suspensions s
            LEFT JOIN annotations a ON a.id = s.annotation_id
            LEFT JOIN comments m ON m.id = s.comment_id
            WHERE s.lifted_at IS NULL AND s.ends_at > :now ORDER BY s.id DESC LIMIT 100""", time_now).fetchall()
    return {"waiting": list(waiting.values()), "hidden": [target(r) for r in [*notes, *comments]],
            "suspended": [{"id": r["id"], "createdAt": r["created_at"], "suspendedUntil": r["ends_at"], "strikes": r["strikes"],
                           "text": r["note"] if r["comment_id"] is None else r["text"]} for r in suspended]}


def moderate(moderator_id, annotation_id, comment_id, action):
    """Carries out "hide", "keep" (close the reports) or "restore". False if there is nothing to do."""
    ids = {"note": annotation_id, "comment": comment_id}
    same = "comment_id IS NULL" if comment_id is None else "comment_id = :comment"
    with connect() as c:
        if action != "keep":
            hide = action == "hide"
            if comment_id is None:
                found = c.execute(f"""UPDATE annotations SET status = '{'hidden' if hide else 'published'}'
                                      WHERE id = :note AND status = '{'published' if hide else 'hidden'}'
                                      RETURNING user_id""", {"note": annotation_id}).fetchone()
            else:
                found = c.execute(f"""UPDATE comments SET hidden = {int(hide)} WHERE id = :comment
                                      AND annotation_id = :note AND hidden = {int(not hide)} RETURNING user_id""", ids).fetchone()
            if not found:
                return False
            # Only the latest decision matters to the writer.
            c.execute(f"DELETE FROM notifications WHERE annotation_id = :note AND {same} AND kind IS NOT NULL", ids)
            _notify(c, found["user_id"], annotation_id, comment_id, "hidden" if hide else "restored")
            if hide:
                c.execute("""INSERT INTO strikes (user_id, annotation_id, comment_id, created_at)
                             VALUES (:user, :note, :comment, :now)""", {**ids, "user": found["user_id"], "now": now()})
            else:
                c.execute(f"DELETE FROM strikes WHERE annotation_id = :note AND {same}", ids)
        if action == "restore":
            return True
        closed = c.execute(f"""UPDATE reports SET decision = :action, decided_at = :now, decided_by = :moderator
                               WHERE annotation_id = :note AND {same} AND decision IS NULL""",
                           {**ids, "action": action, "now": now(), "moderator": moderator_id}).rowcount
        return action == "hide" or closed > 0


def suspend(moderator_id, annotation_id, comment_id, days):
    """Suspends whoever wrote a reported or hidden note or comment. days is None for no end.

    A new suspension replaces the current one. False if there is nothing to suspend for.
    """
    ids = {"note": annotation_id, "comment": comment_id}
    same = "r.comment_id IS NULL" if comment_id is None else "r.comment_id = m.id"
    with connect() as c:
        writer = c.execute(f"""
            SELECT u.id, u.is_moderator FROM annotations a
            LEFT JOIN comments m ON m.id = :comment AND m.annotation_id = a.id
            JOIN users u ON u.id = {'a.user_id' if comment_id is None else 'm.user_id'}
            WHERE a.id = :note AND a.status <> 'draft'
                AND ({"a.status = 'hidden'" if comment_id is None else 'm.hidden = 1'}
                     OR EXISTS (SELECT 1 FROM reports r WHERE r.annotation_id = a.id AND {same}))""", ids).fetchone()
        if not writer:
            return False
        if writer["is_moderator"]:
            raise Refused("Moderators cannot be suspended. Take the role away with make_moderator.py first.")
        c.execute("UPDATE suspensions SET lifted_at = :now WHERE user_id = :user AND lifted_at IS NULL",
                  {"now": now(), "user": writer["id"]})
        end = NO_END
        if days is not None:
            end = datetime.fromtimestamp(time.time() + days * DAY, timezone.utc).isoformat(timespec="milliseconds")
        c.execute("""INSERT INTO suspensions (user_id, annotation_id, comment_id, created_at, created_by, ends_at)
                     VALUES (:user, :note, :comment, :now, :moderator, :end)""",
                  {**ids, "user": writer["id"], "now": now(), "moderator": moderator_id, "end": end.replace("+00:00", "Z")})
        return True


def lift_suspension(suspension_id):
    with connect() as c:
        return c.execute("UPDATE suspensions SET lifted_at = :now WHERE id = :id AND lifted_at IS NULL AND ends_at > :now",
                         {"now": now(), "id": suspension_id}).rowcount > 0


def set_moderator(username, on):
    """False if there is no such account."""
    with connect() as c:
        return c.execute("UPDATE users SET is_moderator = :on WHERE lower(username) = lower(:username)",
                         {"on": int(on), "username": username}).rowcount > 0
