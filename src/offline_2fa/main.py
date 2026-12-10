import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import dotenv_values
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from offline_2fa.auth import router as auth_router
from offline_2fa.database import initialize_database
from offline_2fa.request_limits import RequestBodyLimit
from offline_2fa.totp import load_totp_settings, router as totp_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    env_file = dotenv_values(".env", interpolate=False)
    database_path = os.environ.get(
        "OFFLINE_2FA_DATABASE_PATH", env_file.get("OFFLINE_2FA_DATABASE_PATH")
    )
    if not database_path or not database_path.strip() or "\x00" in database_path:
        raise RuntimeError("OFFLINE_2FA_DATABASE_PATH must be set to a SQLite file path.")

    key = os.environ.get("OFFLINE_2FA_TOTP_KEY", env_file.get("OFFLINE_2FA_TOTP_KEY"))
    drift = os.environ.get("OFFLINE_2FA_TOTP_DRIFT_STEPS", env_file.get("OFFLINE_2FA_TOTP_DRIFT_STEPS", "1"))
    app.state.totp_cipher, app.state.totp_drift = load_totp_settings(key, drift)

    path = Path(database_path)
    try:
        initialize_database(path)
    except (OSError, sqlite3.Error):
        raise RuntimeError(
            "Could not initialize SQLite. Check OFFLINE_2FA_DATABASE_PATH and database permissions."
        ) from None
    app.state.database_path = path
    yield


app = FastAPI(
    title="Offline 2FA Service",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)


app.add_middleware(RequestBodyLimit)
app.include_router(auth_router)
app.include_router(totp_router)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": "Invalid request data."}, status_code=422)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
