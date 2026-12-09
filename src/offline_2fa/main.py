import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import dotenv_values
from fastapi import FastAPI

from offline_2fa.database import initialize_database


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    env_file = dotenv_values(".env", interpolate=False)
    database_path = os.environ.get(
        "OFFLINE_2FA_DATABASE_PATH", env_file.get("OFFLINE_2FA_DATABASE_PATH")
    )
    if not database_path or not database_path.strip() or "\x00" in database_path:
        raise RuntimeError("OFFLINE_2FA_DATABASE_PATH must be set to a SQLite file path.")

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


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
