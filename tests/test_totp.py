import base64
import hashlib
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pyotp
from fastapi.testclient import TestClient

from offline_2fa.auth import PASSWORD_HASHER
from offline_2fa.database import database_connection
from offline_2fa.main import app
from offline_2fa.totp import load_totp_settings, matching_step


class TotpAlgorithmTest(unittest.TestCase):
    def test_rfc6238_vectors(self) -> None:
        vectors = (
            (59, "94287082", "46119246", "90693936"),
            (1111111109, "07081804", "68084774", "25091201"),
            (1111111111, "14050471", "67062674", "99943326"),
            (1234567890, "89005924", "91819424", "93441116"),
            (2000000000, "69279037", "90698825", "38618901"),
            (20000000000, "65353130", "77737706", "47863826"),
        )
        algorithms = (
            (hashlib.sha1, 20),
            (hashlib.sha256, 32),
            (hashlib.sha512, 64),
        )
        for now, *codes in vectors:
            for (digest, size), code in zip(algorithms, codes):
                with self.subTest(now=now, digest=digest.__name__):
                    secret = base64.b32encode((b"1234567890" * 7)[:size]).decode()
                    totp = pyotp.TOTP(secret, digits=8, digest=digest)
                    self.assertEqual(matching_step(totp, code, now, 0), now // 30)

    def test_drift_boundaries(self) -> None:
        totp = pyotp.TOTP("JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP")
        now = 1_234_567_890
        current = now // 30
        for offset in (-2, -1, 0, 1, 2):
            with self.subTest(offset=offset):
                code = totp.generate_otp(current + offset)
                expected = current + offset if abs(offset) <= 1 else None
                self.assertEqual(matching_step(totp, code, now, 1), expected)

    def test_invalid_settings(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "OFFLINE_2FA_TOTP_KEY"):
            load_totp_settings("bad-key", "1")
        with self.assertRaisesRegex(RuntimeError, "OFFLINE_2FA_TOTP_DRIFT_STEPS"):
            load_totp_settings(base64.b64encode(bytes(32)).decode(), "3")


class TotpApiTest(unittest.TestCase):
    now = 1_234_567_890

    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.database = Path(directory) / "test.sqlite3"
        self.enterContext(patch.dict("os.environ", {
            "OFFLINE_2FA_DATABASE_PATH": str(self.database),
            "OFFLINE_2FA_TOTP_KEY": base64.b64encode(bytes(32)).decode(),
            "OFFLINE_2FA_TOTP_DRIFT_STEPS": "1",
        }))
        self.enterContext(patch("offline_2fa.totp.time.time", return_value=self.now))
        self.client = self.enterContext(TestClient(app, base_url="https://testserver"))
        with database_connection(self.database) as connection:
            connection.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                ("alice", PASSWORD_HASHER.hash("example password")),
            )

    def login(self) -> str:
        response = self.client.post(
            "/auth/login", json={"username": "alice", "password": "example password"}
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["challenge_token"]

    def enroll(self, token: str) -> pyotp.TOTP:
        response = self.client.post("/auth/totp/enroll", json={"challenge_token": token})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        data = response.json()
        self.assertTrue(base64.b64decode(data["qr_png_base64"]).startswith(b"\x89PNG\r\n\x1a\n"))
        return pyotp.parse_uri(data["otpauth_uri"])

    def verify(self, token: str, code: str):
        return self.client.post("/auth/totp/verify", json={"challenge_token": token, "code": code})

    def test_enrollment_and_subsequent_login(self) -> None:
        challenge = self.login()
        authenticator = self.enroll(challenge)
        self.assertEqual(self.enroll(challenge).secret, authenticator.secret)
        self.assertEqual(self.client.get("/auth/session").status_code, 401)

        with database_connection(self.database) as connection:
            nonce, ciphertext, confirmed = connection.execute(
                "SELECT secret_nonce, secret_ciphertext, confirmed_at FROM totp_enrollments"
            ).fetchone()
        self.assertEqual(len(nonce), 12)
        self.assertNotIn(authenticator.secret.encode(), ciphertext)
        self.assertIsNone(confirmed)

        code = authenticator.generate_otp(self.now // 30)
        self.assertEqual(self.verify(challenge, code).status_code, 204)
        self.assertEqual(self.client.get("/auth/session").json()["username"], "alice")
        self.client.post("/auth/logout")

        next_challenge = self.login()
        response = self.client.post("/auth/totp/enroll", json={"challenge_token": next_challenge})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.verify(next_challenge, code).status_code, 401)
        with patch("offline_2fa.totp.time.time", return_value=self.now + 30):
            next_code = authenticator.generate_otp(self.now // 30 + 1)
            self.assertEqual(self.verify(next_challenge, next_code).status_code, 204)

    def test_modified_ciphertext_is_rejected(self) -> None:
        challenge = self.login()
        authenticator = self.enroll(challenge)
        with database_connection(self.database) as connection:
            ciphertext = connection.execute(
                "SELECT secret_ciphertext FROM totp_enrollments"
            ).fetchone()[0]
            changed = bytes([ciphertext[0] ^ 1]) + ciphertext[1:]
            connection.execute("UPDATE totp_enrollments SET secret_ciphertext = ?", (changed,))
        response = self.verify(challenge, authenticator.generate_otp(self.now // 30))
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("set-cookie", response.headers)

    def test_concurrent_requests_with_same_code_issue_at_most_one_session(self) -> None:
        challenges = (self.login(), self.login())
        authenticator = self.enroll(challenges[0])
        code = authenticator.generate_otp(self.now // 30)
        with ThreadPoolExecutor(max_workers=2) as executor:
            attempts = [executor.submit(self.verify, challenge, code) for challenge in challenges]
            self.assertCountEqual([attempt.result().status_code for attempt in attempts], [204, 401])
        with database_connection(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sessions").fetchone(), (1,))
