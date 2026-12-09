import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


SCHEMA_VERSION = 1

INITIAL_SCHEMA = (
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin'))
    )
    """,
    """
    CREATE TABLE login_challenges (
        token_hash TEXT PRIMARY KEY NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY NOT NULL,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE totp_enrollments (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
        secret_ciphertext BLOB NOT NULL,
        secret_nonce BLOB NOT NULL,
        confirmed_at INTEGER
    )
    """,
    """
    CREATE TABLE used_totp_steps (
        enrollment_id INTEGER NOT NULL REFERENCES totp_enrollments(id) ON DELETE CASCADE,
        time_step INTEGER NOT NULL,
        PRIMARY KEY (enrollment_id, time_step)
    )
    """,
    """
    CREATE TABLE recovery_codes (
        id INTEGER PRIMARY KEY,
        enrollment_id INTEGER NOT NULL REFERENCES totp_enrollments(id) ON DELETE CASCADE,
        code_hash TEXT NOT NULL,
        used_at INTEGER,
        UNIQUE (enrollment_id, code_hash)
    )
    """,
    """
    CREATE TABLE audit_events (
        id INTEGER PRIMARY KEY,
        event_type TEXT NOT NULL,
        actor_id INTEGER,
        target_id INTEGER,
        occurred_at INTEGER NOT NULL,
        result TEXT NOT NULL,
        request_id TEXT NOT NULL
    )
    """,
)


@contextmanager
def database_connection(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection


def initialize_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with database_connection(path) as connection:
        # Serialize concurrent startups before reading the schema version.
        connection.execute("BEGIN IMMEDIATE")
        version = connection.execute("PRAGMA user_version").fetchone()[0]

        if version == 0:
            for statement in INITIAL_SCHEMA:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            raise RuntimeError("Unsupported SQLite schema version.")
