import hashlib
import re
import secrets
import sqlite3
import time

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from offline_2fa.database import database_connection


MAX_USERNAME_LENGTH = 128
MAX_PASSWORD_LENGTH = 256
CHALLENGE_TTL = 300
SESSION_TTL = 28_800
SESSION_COOKIE = "__Host-offline_2fa_session"
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
PASSWORD_HASHER = PasswordHasher(type=Type.ID)
DUMMY_PASSWORD_HASH = PASSWORD_HASHER.hash(secrets.token_urlsafe(32))

router = APIRouter(prefix="/auth")
cookie_options = {"secure": True, "httponly": True, "samesite": "strict", "path": "/"}


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=MAX_USERNAME_LENGTH)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class LoginChallenge(BaseModel):
    challenge_token: str
    expires_in: int


class SessionIdentity(BaseModel):
    user_id: int
    username: str
    role: str


class ErrorResponse(BaseModel):
    detail: str


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def complete_verified_challenge(
    connection: sqlite3.Connection, challenge_token: str, verified_user_id: int
) -> str | None:
    """Exchange a challenge after its user's second factor is verified.

    Call within the same transaction that records second-factor consumption.
    """
    now = int(time.time())
    consumed = connection.execute(
        "DELETE FROM login_challenges WHERE token_hash = ? AND user_id = ? "
        "AND expires_at > ? RETURNING user_id",
        (token_hash(challenge_token), verified_user_id, now),
    ).fetchone()
    if consumed is None:
        return None

    session_token = secrets.token_urlsafe(32)
    connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (token_hash(session_token), verified_user_id, now + SESSION_TTL),
    )
    return session_token


def set_session_cookie(response: Response, session_token: str) -> None:
    response.set_cookie(SESSION_COOKIE, session_token, max_age=SESSION_TTL, **cookie_options)


@router.post(
    "/login",
    responses={code: {"model": ErrorResponse} for code in (401, 413, 422)},
)
def login(credentials: Credentials, request: Request, response: Response) -> LoginChallenge:
    with database_connection(request.app.state.database_path) as connection:
        user = connection.execute(
            "SELECT id, password_hash FROM users WHERE username = ?", (credentials.username,)
        ).fetchone()
        stored_hash = user[1] if user else DUMMY_PASSWORD_HASH
        try:
            PASSWORD_HASHER.verify(stored_hash, credentials.password)
        except (VerificationError, InvalidHashError):
            raise HTTPException(status_code=401, detail="Invalid username or password.") from None
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid username or password.")

        challenge_token = secrets.token_urlsafe(32)
        now = int(time.time())
        connection.execute("DELETE FROM login_challenges WHERE expires_at <= ?", (now,))
        connection.execute(
            "INSERT INTO login_challenges (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (token_hash(challenge_token), user[0], now + CHALLENGE_TTL),
        )

    response.headers["Cache-Control"] = "no-store"
    return LoginChallenge(challenge_token=challenge_token, expires_in=CHALLENGE_TTL)


@router.get("/session", responses={401: {"model": ErrorResponse}})
def get_session(request: Request, response: Response) -> SessionIdentity:
    token = request.cookies.get(SESSION_COOKIE, "")
    if TOKEN_PATTERN.fullmatch(token):
        with database_connection(request.app.state.database_path) as connection:
            identity = connection.execute(
                "SELECT users.id, users.username, users.role FROM sessions "
                "JOIN users ON users.id = sessions.user_id "
                "WHERE sessions.token_hash = ? AND sessions.expires_at > ?",
                (token_hash(token), int(time.time())),
            ).fetchone()
        if identity is not None:
            response.headers["Cache-Control"] = "no-store"
            return SessionIdentity(user_id=identity[0], username=identity[1], role=identity[2])

    raise HTTPException(status_code=401, detail="A valid session is required.")


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE, "")
    if TOKEN_PATTERN.fullmatch(token):
        with database_connection(request.app.state.database_path) as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    response.delete_cookie(SESSION_COOKIE, **cookie_options)
    response.headers["Cache-Control"] = "no-store"
