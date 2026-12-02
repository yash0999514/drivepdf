"""Local storage and SQLite/PostgreSQL adapter shared by API and worker processes."""
import contextlib
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
ROOT = Path(os.getenv("DRIVEPDF_DATA") or os.getenv("PDFPILOT_DATA") or str(Path.home() / ".drivepdf")).expanduser().resolve()
PG = os.getenv("DATABASE_URL", "")
TTL = int(os.getenv("WORKSPACE_MINUTES", "60")) * 60
MAX_UPLOAD = 24 * 1024**2
CHILD_SLOTS = threading.BoundedSemaphore(4)

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_versions(version INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS spaces(id TEXT PRIMARY KEY, touched DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS docs(
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    active TEXT NOT NULL,
    created DOUBLE PRECISION NOT NULL,
    digest TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS docs_space ON docs(ws, created);
CREATE TABLE IF NOT EXISTS versions(
    id TEXT PRIMARY KEY,
    doc TEXT NOT NULL REFERENCES docs(id) ON DELETE CASCADE,
    parent TEXT,
    label TEXT NOT NULL,
    file TEXT NOT NULL,
    pages INTEGER NOT NULL,
    size INTEGER NOT NULL,
    signed INTEGER NOT NULL,
    created DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS versions_doc ON versions(doc, created);
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
    req TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    step INTEGER NOT NULL,
    result TEXT NOT NULL,
    error TEXT NOT NULL,
    created DOUBLE PRECISION NOT NULL,
    touched DOUBLE PRECISION NOT NULL,
    UNIQUE(ws, req)
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created);
CREATE TABLE IF NOT EXISTS messages(
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
    thread TEXT NOT NULL,
    role TEXT NOT NULL,
    body TEXT NOT NULL,
    created DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS recipes(
    id TEXT PRIMARY KEY,
    ws TEXT NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    steps TEXT NOT NULL,
    created DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS users(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    space_id TEXT NOT NULL UNIQUE REFERENCES spaces(id) ON DELETE CASCADE,
    created DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions(
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created DOUBLE PRECISION NOT NULL,
    expires DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS sessions_exp ON sessions(expires);
"""


class DB:
    """Thin parameterized query wrapper supporting SQLite (?) and PostgreSQL (%s)."""

    def __init__(self, con):
        self.con = con

    def sql(self, stmt, args=()):
        query = stmt.replace("?", "%s") if PG else stmt
        return self.con.execute(query, args)

    def one(self, stmt, args=()):
        row = self.sql(stmt, args).fetchone()
        return dict(row) if row is not None else None

    def all(self, stmt, args=()):
        return [dict(row) for row in self.sql(stmt, args)]


@contextlib.contextmanager
def db():
    if PG:
        import psycopg
        from psycopg.rows import dict_row

        con = psycopg.connect(PG, row_factory=dict_row)
    else:
        con = sqlite3.connect(ROOT / "workspace.sqlite", timeout=25)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
    try:
        yield DB(con)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def init():
    ROOT.mkdir(exist_ok=True, parents=True, mode=0o700)
    with db() as conn:
        if not PG:
            conn.sql("PRAGMA journal_mode=WAL")
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                conn.sql(stmt)
        conn.sql("INSERT INTO schema_versions VALUES (1) ON CONFLICT(version) DO NOTHING")


def uid():
    return secrets.token_hex(16)


def now():
    return time.time()


def space_dir(ws):
    return ROOT / ws


def new_file(ws):
    return space_dir(ws) / uid()


def run_child(action, *, cancel=None, timeout=100, **params):
    """Execute a PDF engine action inside an isolated subprocess with resource caps."""
    request = json.dumps({"action": action, "params": params}, default=str)
    if not CHILD_SLOTS.acquire(timeout=8):
        raise ValueError("The local processor is busy. Try again in a moment.")
    try:
        # Strip server credentials before spawning document-processing subprocesses.
        env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "DATABASE_URL", "CELERY_BROKER_URL")}
        with subprocess.Popen(
            [sys.executable, "-m", "backend.child"],
            cwd=BASE,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as proc:
            deadline = time.monotonic() + timeout
            try:
                while True:
                    try:
                        stdout, _ = proc.communicate(request, timeout=0.4)
                        break
                    except subprocess.TimeoutExpired:
                        request = None
                        if cancel and cancel():
                            raise ValueError("Job cancelled.")
                        if time.monotonic() > deadline:
                            raise ValueError("This operation took too long.")
                if proc.returncode or not stdout.strip():
                    raise ValueError("The PDF processor stopped before finishing.")
                data = json.loads(stdout.strip().splitlines()[-1])
                if "error" in data:
                    raise ValueError(data["error"])
                return data["result"]
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
    finally:
        CHILD_SLOTS.release()


def reap():
    """Remove expired login sessions and orphaned unlinked spaces."""
    expired_filter = (
        "touched<? AND NOT EXISTS (SELECT 1 FROM users WHERE users.space_id=spaces.id) "
        "AND NOT EXISTS (SELECT 1 FROM jobs WHERE jobs.ws=spaces.id AND status IN ('queued','processing'))"
    )
    with db() as conn:
        conn.sql("DELETE FROM sessions WHERE expires<?", (now(),))
        cutoff = now() - TTL
        stale = conn.all(f"SELECT id FROM spaces WHERE {expired_filter}", (cutoff,))
        removed = []
        for row in stale:
            if conn.sql(f"DELETE FROM spaces WHERE id=? AND {expired_filter}", (row["id"], cutoff)).rowcount:
                removed.append(row["id"])
    for key in removed:
        shutil.rmtree(space_dir(key), ignore_errors=True)
