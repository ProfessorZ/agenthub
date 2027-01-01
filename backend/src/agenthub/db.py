"""SQLite plumbing: connections, schema and timestamp encoding."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
-- One row: a random id, so that `agenthub setup` can tell boards apart. The
-- path will not do, because a container sees the same folder under another one.
CREATE TABLE IF NOT EXISTS board (id TEXT NOT NULL);
INSERT INTO board SELECT lower(hex(randomblob(6))) WHERE NOT EXISTS (SELECT 1 FROM board);

-- What the server was last started with, for programs that use the database next
-- to it, such as the board's tools in an agent's plugin.
CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    repo_url TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'other',
    description TEXT NOT NULL DEFAULT '',
    current_project_id TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    -- Folder of the project whose permanent team this agent belongs to.
    team TEXT
);

-- What an agent wants to know the next time it starts.
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS memories_agent ON memories(agent, id);

CREATE TABLE IF NOT EXISTS agent_tokens (
    agent TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

-- Written by the hooks in agents' plugins (agenthub.hook). The id is the kind
-- of agent plus the agent's own session id.
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    kind TEXT NOT NULL,
    folder TEXT NOT NULL,
    state TEXT NOT NULL,
    started_at TEXT NOT NULL,
    last_event_at TEXT NOT NULL,
    ended_at TEXT,
    pid INTEGER,
    pid_started TEXT,
    -- For a subagent: the session that started it.
    parent TEXT,
    -- For a subagent without a place in the team: its type. It has no name.
    role TEXT,
    -- The sort of tool used last, see agenthub.hook.
    activity TEXT
);
CREATE INDEX IF NOT EXISTS sessions_agent ON sessions(agent);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id),
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    priority INTEGER NOT NULL DEFAULT 1,
    created_by TEXT NOT NULL,
    assignee TEXT,
    -- 1 if somebody chose the assignee. 0 if the task is only held for whoever
    -- asked a question about it.
    assignee_chosen INTEGER NOT NULL DEFAULT 0,
    reserved_until TEXT,
    claimed_by TEXT,
    lease_expires_at TEXT,
    handoff TEXT,
    branch TEXT,
    pr_url TEXT,
    commit_sha TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS tasks_queue ON tasks(status, priority DESC, created_at);
CREATE INDEX IF NOT EXISTS tasks_project ON tasks(project_id, status);

CREATE TABLE IF NOT EXISTS task_dependencies (
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    depends_on_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    PRIMARY KEY (task_id, depends_on_id)
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT REFERENCES projects(id),
    task_id INTEGER REFERENCES tasks(id),
    sender TEXT NOT NULL,
    recipient TEXT,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_recipient ON messages(recipient, id);

CREATE TABLE IF NOT EXISTS message_reads (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    reader TEXT NOT NULL,
    read_at TEXT NOT NULL,
    PRIMARY KEY (message_id, reader)
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id),
    task_id INTEGER REFERENCES tasks(id),
    asked_by TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'question',
    body TEXT NOT NULL,
    blocking INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'open',
    answer TEXT,
    answered_by TEXT,
    created_at TEXT NOT NULL,
    answered_at TEXT
);
CREATE INDEX IF NOT EXISTS questions_status ON questions(status, id);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL DEFAULT 'note',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT,
    task_id INTEGER,
    actor TEXT NOT NULL,
    type TEXT NOT NULL,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_project ON events(project_id, id);
CREATE INDEX IF NOT EXISTS events_task ON events(task_id, id);
"""


# (table, column, declaration) for columns added after the first release.
_ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("tasks", "reserved_until", "TEXT"),
    ("tasks", "assignee_chosen", "INTEGER NOT NULL DEFAULT 0"),
    ("agents", "team", "TEXT"),
    ("sessions", "parent", "TEXT"),
    ("sessions", "role", "TEXT"),
    ("sessions", "activity", "TEXT"),
)


@contextmanager
def connect(path: Path | str, busy_timeout_ms: int = 10_000) -> Iterator[sqlite3.Connection]:
    """Open a connection to the board database and close it afterwards.

    Connections are cheap with SQLite, so every request opens its own instead
    of sharing one across threads.

    Args:
        path: Location of the database file.
        busy_timeout_ms: How long to wait for another writer before giving up.

    Yields:
        A connection in autocommit mode; use `transaction` to group writes.
    """
    # check_same_thread is off because FastAPI may run the setup and teardown
    # of a request-scoped dependency on different worker threads.
    conn = sqlite3.connect(
        path, isolation_level=None, check_same_thread=False, timeout=busy_timeout_ms / 1000
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
    try:
        yield conn
    finally:
        conn.close()


def make_private(path: Path) -> None:
    """Create the database file if needed and restrict it to its owner.

    SQLite would create it readable by every local user. Its WAL and SHM
    side files inherit the main file's permissions, so fixing this one file
    covers all three.

    Args:
        path: Location of the database file.
    """
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)


def migrate(conn: sqlite3.Connection) -> None:
    """Create any missing tables and switch the database to WAL mode.

    Args:
        conn: Connection to the database to prepare.
    """
    # WAL lets the web board keep reading while an agent holds a write lock.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    # CREATE TABLE IF NOT EXISTS leaves an existing table untouched, so columns
    # introduced after the first release have to be added to older databases.
    for table, column, declaration in _ADDED_COLUMNS:
        present = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def _read_value(path: Path, query: str) -> str | None:
    """Read one value from a database that may not exist, or may be older."""
    try:
        # mode=ro: asking must not create an empty board.
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            row = conn.execute(query).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    return None if row is None else str(row[0])


def board_id(path: Path) -> str | None:
    """Read which board a database file holds.

    Args:
        path: Location of the database file.

    Returns:
        The board's id, or None if there is no board that has one.
    """
    return _read_value(path, "SELECT id FROM board")


def board_owner(path: Path) -> str | None:
    """Read who owns the board in a database file, according to its server.

    Args:
        path: Location of the database file.

    Returns:
        The owner's name, or None if no server has noted it yet.
    """
    return _read_value(path, "SELECT value FROM settings WHERE name = 'owner'")


def save_owner(conn: sqlite3.Connection, owner: str) -> None:
    """Note who owns the board. Only for the server, which decides that."""
    conn.execute("INSERT OR REPLACE INTO settings (name, value) VALUES ('owner', ?)", (owner,))


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a block as one atomic write.

    Args:
        conn: Connection in autocommit mode.

    Yields:
        The same connection, inside a transaction.
    """
    # IMMEDIATE takes the write lock up front, so two agents racing for the
    # queue wait for each other instead of failing mid-transaction.
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextmanager
def snapshot(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a block of reads against one consistent view of the board.

    A page such as a task's detail is assembled from several queries. Without
    this an agent's write could land between them and the page would show a
    state that never existed. Unlike `transaction` it takes no write lock, so
    reads keep working while a writer is busy.

    Args:
        conn: Connection in autocommit mode.

    Yields:
        The same connection, inside a read transaction.
    """
    conn.execute("BEGIN")
    try:
        yield conn
    finally:
        conn.execute("ROLLBACK")


def is_busy(error: sqlite3.OperationalError) -> bool:
    """Tell whether SQLite gave up waiting for another writer.

    Args:
        error: The error raised by SQLite.

    Returns:
        True for a lock timeout, which is worth retrying; False otherwise.
    """
    return "locked" in str(error) or "busy" in str(error)


def to_iso(moment: datetime) -> str:
    """Encode a timestamp so that string order equals chronological order.

    Args:
        moment: Timezone-aware timestamp.

    Returns:
        UTC ISO-8601 text with fixed millisecond precision.
    """
    return moment.astimezone(UTC).isoformat(timespec="milliseconds")


def from_iso(value: str | None) -> datetime | None:
    """Decode a timestamp written by `to_iso`.

    Args:
        value: Stored text, or None for an unset column.

    Returns:
        The timestamp, or None.
    """
    if value is None:
        return None
    return datetime.fromisoformat(value)


def utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def like_pattern(query: str) -> str:
    r"""Build an escaped SQLite ``LIKE`` pattern matching ``query`` anywhere.

    Args:
        query: Raw search text.

    Returns:
        Pattern suitable for ``LIKE ? ESCAPE '\'``.
    """
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
