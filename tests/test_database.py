import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from offline_2fa.database import INITIAL_SCHEMA, database_connection, initialize_database


class DatabaseTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.path = Path(temporary_directory.name) / "data" / "test.sqlite3"

    def test_restart_preserves_data(self) -> None:
        initialize_database(self.path)
        with database_connection(self.path) as connection:
            connection.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                ("alice", "test-hash"),
            )

        initialize_database(self.path)

        with database_connection(self.path) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertEqual(
                connection.execute("SELECT username, role FROM users").fetchall(),
                [("alice", "user")],
            )

    def test_failed_transaction_rolls_back_user_insert(self) -> None:
        initialize_database(self.path)
        insert_user = "INSERT INTO users (username, password_hash) VALUES (?, ?)"

        with self.assertRaises(sqlite3.IntegrityError):
            with database_connection(self.path) as connection:
                connection.execute(insert_user, ("alice", "test-hash"))
                connection.execute(insert_user, ("alice", "another-test-hash"))

        with database_connection(self.path) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM users").fetchone(), (0,))

    def test_failed_migration_rolls_back_schema_and_version(self) -> None:
        with patch(
            "offline_2fa.database.INITIAL_SCHEMA",
            (*INITIAL_SCHEMA, "CREATE TABLE users (duplicate INTEGER)"),
        ):
            with self.assertRaises(sqlite3.OperationalError):
                initialize_database(self.path)

        with database_connection(self.path) as connection:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone(), (0,))
            self.assertEqual(
                connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall(),
                [],
            )
        initialize_database(self.path)

    def test_concurrent_connections_can_consume_codes_only_once(self) -> None:
        initialize_database(self.path)
        with database_connection(self.path) as connection:
            connection.execute(
                "INSERT INTO users (id, username, password_hash) VALUES (1, 'alice', 'test-hash')"
            )
            connection.execute(
                "INSERT INTO totp_enrollments "
                "(id, user_id, secret_ciphertext, secret_nonce) VALUES (1, 1, ?, ?)",
                (b"test-ciphertext", b"test-nonce"),
            )
            connection.execute(
                "INSERT INTO recovery_codes (enrollment_id, code_hash) VALUES (1, 'test-hash')"
            )

        def consume_codes() -> tuple[int, int]:
            with database_connection(self.path) as connection:
                used_step = connection.execute(
                    "INSERT INTO used_totp_steps (enrollment_id, time_step) VALUES (1, 42) "
                    "ON CONFLICT (enrollment_id, time_step) DO NOTHING"
                ).rowcount
                used_code = connection.execute(
                    "UPDATE recovery_codes SET used_at = 100 "
                    "WHERE enrollment_id = 1 AND code_hash = 'test-hash' AND used_at IS NULL"
                ).rowcount
                return used_step, used_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            attempts = [executor.submit(consume_codes) for _ in range(2)]
            self.assertCountEqual([attempt.result() for attempt in attempts], [(1, 1), (0, 0)])

    def test_future_schema_is_rejected(self) -> None:
        self.path.parent.mkdir()
        with database_connection(self.path) as connection:
            connection.execute("PRAGMA user_version = 2")

        with self.assertRaisesRegex(RuntimeError, "Unsupported SQLite schema version"):
            initialize_database(self.path)
