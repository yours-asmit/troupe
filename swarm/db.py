"""SQLite storage. Every thread gets its own connection; WAL lets the pages
read while the fleet writes."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS personas (
  id INTEGER PRIMARY KEY, niche TEXT NOT NULL, name TEXT NOT NULL DEFAULT '',
  hint TEXT NOT NULL DEFAULT '', audience_hint TEXT NOT NULL DEFAULT '',
  card TEXT, start_date TEXT, avatar TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY,
  persona_id INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  day INTEGER NOT NULL, pillar TEXT NOT NULL, format TEXT NOT NULL,
  topic TEXT NOT NULL, goal TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'planned',   -- planned | ready | flagged | approved
  hook TEXT NOT NULL DEFAULT '', caption TEXT NOT NULL DEFAULT '',
  hashtags TEXT NOT NULL DEFAULT '[]', image_prompt TEXT NOT NULL DEFAULT '',
  drafts TEXT NOT NULL DEFAULT '[]', issues TEXT NOT NULL DEFAULT '[]',
  edited INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT '',
  UNIQUE (persona_id, day));
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY,
  persona_id INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  state TEXT NOT NULL DEFAULT 'queued',     -- queued | running | done | failed | stopped
  stage TEXT NOT NULL DEFAULT 'Waiting for a free slot',
  done INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, persona_id INTEGER REFERENCES personas(id) ON DELETE CASCADE,
  agent TEXT NOT NULL, message TEXT NOT NULL,
  at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY,
  persona_id INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  state TEXT NOT NULL DEFAULT 'drafting',   -- drafting | review | rendering | done | failed
  stage TEXT NOT NULL DEFAULT 'Waiting for a free slot',
  error TEXT NOT NULL DEFAULT '', file TEXT NOT NULL DEFAULT '',
  seconds REAL NOT NULL DEFAULT 0, source TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS shots (
  id INTEGER PRIMARY KEY,
  video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
  pos INTEGER NOT NULL, kind TEXT NOT NULL,  -- avatar (talks to camera) | scene (cutaway)
  line TEXT NOT NULL, frame_prompt TEXT NOT NULL, motion TEXT NOT NULL,
  shows_persona INTEGER NOT NULL DEFAULT 0,
  frame TEXT NOT NULL DEFAULT '', audio TEXT NOT NULL DEFAULT '', clip TEXT NOT NULL DEFAULT '',
  job TEXT);
CREATE TABLE IF NOT EXISTS media_calls (
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, model TEXT NOT NULL, role TEXT NOT NULL,
  purpose TEXT NOT NULL, cost_usd REAL NOT NULL, at TEXT NOT NULL DEFAULT (datetime('now')));
CREATE TABLE IF NOT EXISTS llm_calls (
  id INTEGER PRIMARY KEY, purpose TEXT NOT NULL, role TEXT NOT NULL,
  provider TEXT NOT NULL, model TEXT NOT NULL,
  tokens_in INTEGER NOT NULL, tokens_out INTEGER NOT NULL,
  cost_usd REAL NOT NULL, seconds REAL NOT NULL,
  at TEXT NOT NULL DEFAULT (datetime('now')));
"""

JSON_FIELDS = {"avatar", "job", "card", "hashtags", "drafts", "issues"}
_local = threading.local()


def connect() -> sqlite3.Connection:
    path = config.db_path()
    if getattr(_local, "path", None) != path:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn, _local.path = conn, path
    return _local.conn


def init_schema() -> None:
    connect().executescript(SCHEMA)
    if "avatar" not in {r["name"] for r in connect().execute("PRAGMA table_info(personas)")}:
        execute("ALTER TABLE personas ADD COLUMN avatar TEXT")  # Databases from before video.


def init() -> None:
    init_schema()
    # A run that was live when the process died can't still be running.
    execute("UPDATE runs SET state='stopped', stage='Interrupted by a restart' "
            "WHERE state IN ('queued','running')")
    execute("UPDATE videos SET state='failed', stage='Interrupted', error='The app restarted during this "
            "step. Try again to carry on: finished shots are kept.' WHERE state IN ('drafting','rendering')")
    execute("UPDATE personas SET avatar=json_set(avatar, '$.state', 'failed', '$.error', "
            "'The app restarted during this step. Try again.') WHERE json_extract(avatar, '$.state')='working'")


def _decode(row: sqlite3.Row) -> dict:
    out = dict(row)
    for key in JSON_FIELDS & out.keys():
        out[key] = json.loads(out[key]) if out[key] else None
    return out


def all(sql: str, *args) -> list[dict]:
    return [_decode(r) for r in connect().execute(sql, args)]


def one(sql: str, *args) -> dict | None:
    row = connect().execute(sql, args).fetchone()
    return _decode(row) if row else None


def execute(sql: str, *args) -> sqlite3.Cursor:
    return connect().execute(sql, args)


@contextmanager
def transaction():
    conn = connect()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def insert(table: str, **values) -> int:
    cols = ", ".join(values)
    marks = ", ".join("?" * len(values))
    return execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})",
                   *map(_encode, values.values())).lastrowid


def update(table: str, row_id: int, **values) -> None:
    sets = ", ".join(f"{k}=?" for k in values)
    execute(f"UPDATE {table} SET {sets} WHERE id=?", *map(_encode, values.values()), row_id)


def _encode(value):
    return json.dumps(value) if isinstance(value, (dict, list)) else value


def event(persona_id: int, agent: str, message: str) -> None:
    insert("events", persona_id=persona_id, agent=agent, message=message)
