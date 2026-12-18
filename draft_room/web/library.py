"""Local LeDAR accounts and their saved series."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import scrypt, sha256
import json
import re
from secrets import compare_digest, token_bytes, token_urlsafe
import sqlite3
from threading import BoundedSemaphore
from time import time

from draft_room.domain.state import choice_turn, finished, next_move, wins


SESSION_SECONDS = 14 * 24 * 60 * 60


class LibraryError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Each check uses about 33 MB. Run a few at a time so a burst of sign-ins cannot exhaust memory; the rest wait.
HASHING = BoundedSemaphore(4)


def password_hash(password, salt):
    with HASHING:
        return scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)


def session_hash(token):
    return sha256(token.encode("ascii")).digest()


def series_summary(record):
    state = json.loads(record["state"])
    config = state["config"]
    game = len(state["games"]) + 1
    turn = next_move(state)
    if finished(state):
        phase = "Series complete"
    elif choice_turn(state):
        phase = f"Game {game} · Right of Choice"
    elif turn:
        phase = f"Game {game} · " + ("First bans", "First picks", "Second bans", "Final picks")[turn["phase"] - 1]
    else:
        phase = f"Game {game} · Awaiting result"
    return {"id": record["id"], "created": record["created"], "updated": record["updated"],
            "team": config["team"], "opponent": config["opponent"], "format": config["format"],
            "phase": phase, "wins": wins(state)}


class TrackedConnection(sqlite3.Connection):
    """Reports when a closed connection changed rows, so hosted copies of the database can be saved."""

    on_change = None

    def close(self):
        changed = self.total_changes
        super().close()
        if changed and self.on_change:
            self.on_change()


class Library:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        # Called after any connection that changed rows closes, for example to upload a backup.
        self.on_change = None
        with closing(self.connect()) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY COLLATE NOCASE,
                    salt BLOB NOT NULL,
                    password BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token BLOB PRIMARY KEY,
                    username TEXT NOT NULL REFERENCES users(username),
                    expires INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS series (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL REFERENCES users(username),
                    created TEXT NOT NULL,
                    updated TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL,
                    deleted TEXT
                );
                CREATE INDEX IF NOT EXISTS series_by_user ON series(username, updated DESC);
            """)
            # Libraries created before soft delete lack the column.
            if "deleted" not in {row["name"] for row in conn.execute("PRAGMA table_info(series)")}:
                conn.execute("ALTER TABLE series ADD COLUMN deleted TEXT")
                conn.commit()

    def connect(self):
        conn = sqlite3.connect(self.path, factory=TrackedConnection)
        conn.on_change = self.on_change
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def set_password(self, name, password):
        """Provision or reset a local account from the server machine."""
        name = name.strip() if isinstance(name, str) else ""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", name):
            raise LibraryError(400, "Use a username with 3–32 letters, numbers, dots, underscores, or hyphens.")
        if not isinstance(password, str) or not 8 <= len(password) <= 128:
            raise LibraryError(400, "Use a password with 8–128 characters.")
        salt = token_bytes(16)
        digest = password_hash(password, salt)
        with closing(self.connect()) as conn, conn:
            conn.execute("""
                INSERT INTO users (username, salt, password) VALUES (?, ?, ?)
                ON CONFLICT(username) DO UPDATE SET salt = excluded.salt, password = excluded.password
            """, (name, salt, digest))
            conn.execute("DELETE FROM sessions WHERE username = ?", (name,))

    def has_password(self, name, password):
        """True when the account exists and the password matches, without starting a session."""
        if (not isinstance(name, str) or not isinstance(password, str) or not 8 <= len(password) <= 128
                or not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", name.strip())):
            return False
        with closing(self.connect()) as conn:
            user = conn.execute("SELECT salt, password FROM users WHERE username = ?", (name.strip(),)).fetchone()
        return bool(user) and compare_digest(password_hash(password, user["salt"]), user["password"])

    def disable(self, name):
        """Block sign-in with an unknown random password and end the account's sessions. Series are kept."""
        with closing(self.connect()) as conn, conn:
            changed = conn.execute("UPDATE users SET salt = ?, password = ? WHERE username = ?",
                                   (token_bytes(16), token_bytes(32), name)).rowcount
            conn.execute("DELETE FROM sessions WHERE username = ?", (name,))
        return bool(changed)

    def usernames(self):
        with closing(self.connect()) as conn:
            return [row["username"] for row in conn.execute("SELECT username FROM users ORDER BY username COLLATE NOCASE")]

    def authenticate(self, name, password):
        name = name.strip() if isinstance(name, str) else ""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,32}", name) or not isinstance(password, str) or not 8 <= len(password) <= 128:
            raise LibraryError(401, "Username or password is incorrect.")
        token = token_urlsafe(32)
        with closing(self.connect()) as conn, conn:
            user = conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()
            candidate = password_hash(password, user["salt"] if user else bytes(16))
            if user is None or not compare_digest(candidate, user["password"]):
                raise LibraryError(401, "Username or password is incorrect.")
            name = user["username"]
            now = int(time())
            conn.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            conn.execute("INSERT INTO sessions VALUES (?, ?, ?)", (session_hash(token), name, now + SESSION_SECONDS))
        return name, token

    def user(self, token):
        if not token:
            return None
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT username FROM sessions WHERE token = ? AND expires > ?",
                               (session_hash(token), int(time()))).fetchone()
        return row["username"] if row else None

    def sign_out(self, token):
        if token:
            with closing(self.connect()) as conn, conn:
                conn.execute("DELETE FROM sessions WHERE token = ?", (session_hash(token),))

    def list(self, owner):
        with closing(self.connect()) as conn:
            rows = conn.execute("SELECT * FROM series WHERE username = ? AND deleted IS NULL "
                                "ORDER BY updated DESC, rowid DESC", (owner,)).fetchall()
        return [series_summary(row) for row in rows]

    def create(self, owner, state):
        key = token_urlsafe(16)
        now = timestamp()
        with closing(self.connect()) as conn, conn:
            conn.execute("INSERT INTO series(id, username, created, updated, state) VALUES (?, ?, ?, ?, ?)",
                         (key, owner, now, now, json.dumps(state)))
        return key

    def load(self, owner, key):
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT state, revision FROM series WHERE id = ? AND username = ? AND deleted IS NULL",
                               (key, owner)).fetchone()
        if row is None:
            raise LibraryError(404, "Series not found.")
        return json.loads(row["state"]), row["revision"]

    def save(self, owner, key, revision, state):
        with closing(self.connect()) as conn, conn:
            cursor = conn.execute("""
                UPDATE series SET state = ?, updated = ?, revision = revision + 1
                WHERE id = ? AND username = ? AND revision = ? AND deleted IS NULL
            """, (json.dumps(state), timestamp(), key, owner, revision))
            if not cursor.rowcount:
                raise LibraryError(409, "This series changed in another tab. Reopen it to see the latest draft.")
        return revision + 1

    def delete(self, owner, key):
        """Soft delete: the row stays in the database but leaves the owner's list and can no longer be opened."""
        with closing(self.connect()) as conn, conn:
            cursor = conn.execute("UPDATE series SET deleted = ? WHERE id = ? AND username = ? AND deleted IS NULL",
                                  (timestamp(), key, owner))
            if not cursor.rowcount:
                raise LibraryError(404, "Series not found.")
