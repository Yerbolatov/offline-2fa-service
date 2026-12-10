import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from offline_2fa.main import app


class HealthTest(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict("os.environ", {
            "OFFLINE_2FA_TOTP_KEY": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "OFFLINE_2FA_TOTP_DRIFT_STEPS": "1",
        }))
        temporary_directory = TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.database_path = Path(temporary_directory.name) / "test.sqlite3"

    def test_health_returns_ok(self) -> None:
        with patch.dict("os.environ", {"OFFLINE_2FA_DATABASE_PATH": str(self.database_path)}):
            with TestClient(app) as client:
                response = client.get("/health")

        self.assertTrue(self.database_path.is_file())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_startup_requires_database_path(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with patch("offline_2fa.main.dotenv_values", return_value={}):
                with self.assertRaisesRegex(RuntimeError, "OFFLINE_2FA_DATABASE_PATH"):
                    with TestClient(app):
                        self.fail("Startup accepted missing configuration")

    def test_environment_overrides_env_file(self) -> None:
        with patch.dict("os.environ", {"OFFLINE_2FA_DATABASE_PATH": str(self.database_path)}):
            with patch(
                "offline_2fa.main.dotenv_values",
                return_value={"OFFLINE_2FA_DATABASE_PATH": "data/file.sqlite3"},
            ):
                with TestClient(app):
                    self.assertEqual(app.state.database_path, self.database_path)

    def test_blank_environment_value_fails_startup(self) -> None:
        with patch.dict("os.environ", {"OFFLINE_2FA_DATABASE_PATH": " "}):
            with self.assertRaisesRegex(RuntimeError, "OFFLINE_2FA_DATABASE_PATH"):
                with TestClient(app):
                    self.fail("Startup accepted blank configuration")
