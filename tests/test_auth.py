import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import Response
from fastapi.testclient import TestClient

from offline_2fa.auth import (
    PASSWORD_HASHER,
    SESSION_COOKIE,
    complete_verified_challenge,
    set_session_cookie,
    token_hash,
)
from offline_2fa.database import database_connection
from offline_2fa.main import app
from offline_2fa.request_limits import MAX_BODY_BYTES


class AuthTest(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict("os.environ", {
            "OFFLINE_2FA_TOTP_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "OFFLINE_2FA_TOTP_DRIFT_STEPS": "1",
        }))
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / "test.sqlite3"
        self.enterContext(patch.dict("os.environ", {"OFFLINE_2FA_DATABASE_PATH": str(self.database)}))
        self.client = self.enterContext(TestClient(app, base_url="https://testserver"))
        self.password = "example test password"
        with database_connection(self.database) as connection:
            connection.executemany(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (
                    ("alice", PASSWORD_HASHER.hash(self.password)),
                    ("bob", PASSWORD_HASHER.hash(self.password)),
                ),
            )

    def login(self):
        return self.client.post("/auth/login", json={"username": "alice", "password": self.password})

    def test_password_issues_challenge_only_and_stores_salted_hashes(self) -> None:
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("set-cookie", response.headers)
        challenge = response.json()["challenge_token"]
        with database_connection(self.database) as connection:
            hashes = [row[0] for row in connection.execute("SELECT password_hash FROM users")]
            self.assertTrue(all(value.startswith("$argon2id$") for value in hashes))
            self.assertNotEqual(hashes[0], hashes[1])
            self.assertEqual(
                connection.execute("SELECT token_hash FROM login_challenges").fetchone(),
                (token_hash(challenge),),
            )
        self.client.cookies.set(SESSION_COOKIE, challenge)
        self.assertEqual(self.client.get("/auth/session").status_code, 401)

    def test_invalid_credentials_return_the_same_response(self) -> None:
        responses = [
            self.client.post("/auth/login", json={"username": name, "password": "wrong"})
            for name in ("alice", "unknown")
        ]
        self.assertEqual([response.status_code for response in responses], [401, 401])
        self.assertEqual(responses[0].json(), responses[1].json())

    def test_verified_challenge_creates_session_and_logout_revokes_it(self) -> None:
        challenge = self.login().json()["challenge_token"]
        with database_connection(self.database) as connection:
            self.assertIsNone(complete_verified_challenge(connection, challenge, 2))
            token = complete_verified_challenge(connection, challenge, 1)
            self.assertIsNotNone(token)
            self.assertIsNone(complete_verified_challenge(connection, challenge, 1))
            self.assertEqual(
                connection.execute("SELECT token_hash FROM sessions").fetchone(),
                (token_hash(token),),
            )
        cookie_response = Response()
        set_session_cookie(cookie_response, token)
        cookie = cookie_response.headers["set-cookie"]
        for attribute in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"):
            self.assertIn(attribute, cookie)
        self.client.cookies.set(SESSION_COOKIE, token, domain="testserver.local")
        self.assertEqual(self.client.get("/auth/session").json()["username"], "alice")
        self.assertEqual(self.client.post("/auth/logout").status_code, 204)
        self.client.cookies.set(SESSION_COOKIE, token, domain="testserver.local")
        self.assertEqual(self.client.get("/auth/session").status_code, 401)

    def test_expired_sessions_and_challenges_are_rejected(self) -> None:
        expired_challenge = self.login().json()["challenge_token"]
        challenge = self.login().json()["challenge_token"]
        now = int(time.time())
        with database_connection(self.database) as connection:
            connection.execute(
                "UPDATE login_challenges SET expires_at = ? WHERE token_hash = ?",
                (now, token_hash(expired_challenge)),
            )
            self.assertIsNone(complete_verified_challenge(connection, expired_challenge, 1))
            token = complete_verified_challenge(connection, challenge, 1)
            connection.execute("UPDATE sessions SET expires_at = ?", (now,))
        self.client.cookies.set(SESSION_COOKIE, token)
        self.assertEqual(self.client.get("/auth/session").status_code, 401)

    def test_validation_errors_do_not_echo_input(self) -> None:
        secret_input = "private-input-" * 80
        invalid = self.client.post(
            "/auth/login", json={"username": "alice", "password": secret_input}
        )
        malformed = self.client.post(
            "/auth/login", content=b'{"password":"secret"', headers={"Content-Type": "application/json"}
        )
        oversized = self.client.post("/auth/login", content=iter([b"x" * MAX_BODY_BYTES, b"x"]))
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(malformed.status_code, 422)
        self.assertEqual(oversized.status_code, 413)
        self.assertNotIn("private-input", invalid.text)
        self.assertNotIn("secret", malformed.text)
