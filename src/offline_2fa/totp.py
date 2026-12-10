import base64
import hmac
import io
import secrets
import sqlite3
import time

import pyotp
import qrcode
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from qrcode.image.pure import PyPNGImage

from offline_2fa.auth import ErrorResponse, complete_verified_challenge, set_session_cookie, token_hash
from offline_2fa.database import database_connection


router = APIRouter(prefix="/auth/totp")
ISSUER = "Offline 2FA Service"


class ChallengeRequest(BaseModel):
    challenge_token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class VerificationRequest(ChallengeRequest):
    code: str = Field(pattern=r"^[0-9]{6}$")


class EnrollmentDetails(BaseModel):
    otpauth_uri: str
    qr_png_base64: str


def load_totp_settings(key: str | None, drift: str | None) -> tuple[AESGCM, int]:
    try:
        key_bytes = base64.b64decode(key or "", altchars=b"-_", validate=True)
    except ValueError:
        key_bytes = b""
    if len(key_bytes) != 32:
        raise RuntimeError("OFFLINE_2FA_TOTP_KEY must be a Base64-encoded 32-byte key.")

    if drift not in ("0", "1", "2"):
        raise RuntimeError("OFFLINE_2FA_TOTP_DRIFT_STEPS must be 0, 1, or 2.")
    return AESGCM(key_bytes), int(drift)


def matching_step(totp: pyotp.TOTP, code: str, now: int, drift: int) -> int | None:
    current = now // totp.interval
    # Check the current step first, then the nearest earlier and later steps.
    for distance in range(drift + 1):
        candidates = (current,) if distance == 0 else (current - distance, current + distance)
        for step in candidates:
            if step >= 0 and hmac.compare_digest(totp.generate_otp(step), code):
                return step
    return None


def challenge_user(
    connection: sqlite3.Connection, token: str, now: int
) -> tuple[int, str]:
    user = connection.execute(
        "SELECT users.id, users.username FROM login_challenges "
        "JOIN users ON users.id = login_challenges.user_id "
        "WHERE login_challenges.token_hash = ? AND login_challenges.expires_at > ?",
        (token_hash(token), now),
    ).fetchone()
    if user is None:
        raise HTTPException(status_code=401, detail="A valid login challenge is required.")
    return user


def enrollment_secret(cipher: AESGCM, user_id: int, nonce: bytes, ciphertext: bytes) -> str:
    try:
        return cipher.decrypt(nonce, ciphertext, str(user_id).encode()).decode("ascii")
    except (InvalidTag, ValueError):
        raise HTTPException(status_code=503, detail="TOTP enrollment is unavailable.") from None


@router.post(
    "/enroll",
    responses={code: {"model": ErrorResponse} for code in (401, 409, 413, 422, 503)},
)
def enroll(body: ChallengeRequest, request: Request, response: Response) -> EnrollmentDetails:
    cipher = request.app.state.totp_cipher
    with database_connection(request.app.state.database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        user_id, username = challenge_user(connection, body.challenge_token, int(time.time()))
        enrollment = connection.execute(
            "SELECT secret_nonce, secret_ciphertext, confirmed_at FROM totp_enrollments "
            "WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if enrollment is None:
            secret = pyotp.random_base32()
            nonce = secrets.token_bytes(12)
            ciphertext = cipher.encrypt(nonce, secret.encode("ascii"), str(user_id).encode())
            connection.execute(
                "INSERT INTO totp_enrollments (user_id, secret_nonce, secret_ciphertext) "
                "VALUES (?, ?, ?)",
                (user_id, nonce, ciphertext),
            )
        elif enrollment[2] is not None:
            raise HTTPException(status_code=409, detail="TOTP is already enrolled.")
        else:
            secret = enrollment_secret(cipher, user_id, enrollment[0], enrollment[1])

    uri = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)
    png = io.BytesIO()
    qrcode.make(uri, image_factory=PyPNGImage).save(png)
    response.headers["Cache-Control"] = "no-store"
    return EnrollmentDetails(
        otpauth_uri=uri, qr_png_base64=base64.b64encode(png.getvalue()).decode("ascii")
    )


@router.post(
    "/verify",
    status_code=204,
    responses={code: {"model": ErrorResponse} for code in (401, 413, 422, 503)},
)
def verify(body: VerificationRequest, request: Request, response: Response) -> None:
    with database_connection(request.app.state.database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        now = int(time.time())
        user_id, _ = challenge_user(connection, body.challenge_token, now)
        enrollment = connection.execute(
            "SELECT id, secret_nonce, secret_ciphertext FROM totp_enrollments WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if enrollment is None:
            raise HTTPException(status_code=401, detail="Invalid or already used TOTP code.")

        enrollment_id, nonce, ciphertext = enrollment
        secret = enrollment_secret(request.app.state.totp_cipher, user_id, nonce, ciphertext)
        step = matching_step(pyotp.TOTP(secret), body.code, now, request.app.state.totp_drift)
        if step is None:
            raise HTTPException(status_code=401, detail="Invalid or already used TOTP code.")
        consumed = connection.execute(
            "INSERT INTO used_totp_steps (enrollment_id, time_step) VALUES (?, ?) "
            "ON CONFLICT (enrollment_id, time_step) DO NOTHING",
            (enrollment_id, step),
        )
        if consumed.rowcount != 1:
            raise HTTPException(status_code=401, detail="Invalid or already used TOTP code.")

        session_token = complete_verified_challenge(connection, body.challenge_token, user_id)
        if session_token is None:
            raise HTTPException(status_code=401, detail="A valid login challenge is required.")
        connection.execute(
            "UPDATE totp_enrollments SET confirmed_at = ? WHERE id = ? AND confirmed_at IS NULL",
            (now, enrollment_id),
        )

    set_session_cookie(response, session_token)
    response.headers["Cache-Control"] = "no-store"
