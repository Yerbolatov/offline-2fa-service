import argparse
import sqlite3
from getpass import getpass
from pathlib import Path

from offline_2fa.auth import MAX_PASSWORD_LENGTH, MAX_USERNAME_LENGTH, PASSWORD_HASHER
from offline_2fa.database import database_connection, initialize_database


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision a local Offline 2FA user.")
    parser.add_argument("username")
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--role", choices=("user", "admin"), default="user")
    args = parser.parse_args()

    if not args.username.strip() or len(args.username) > MAX_USERNAME_LENGTH:
        parser.error(f"Username must contain 1 to {MAX_USERNAME_LENGTH} characters.")

    password = getpass("Password: ")
    if not password or len(password) > MAX_PASSWORD_LENGTH:
        parser.error(f"Password must contain 1 to {MAX_PASSWORD_LENGTH} characters.")
    if password != getpass("Confirm password: "):
        parser.error("Passwords do not match.")

    initialize_database(args.database)
    password_hash = PASSWORD_HASHER.hash(password)
    with database_connection(args.database) as connection:
        try:
            connection.execute(
                "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                (args.username, password_hash, args.role),
            )
        except sqlite3.IntegrityError:
            parser.error("That username already exists.")
    print("User created.")


if __name__ == "__main__":
    main()
