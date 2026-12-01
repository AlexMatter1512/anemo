"""User accounts and revocable browser sessions for Studio."""

import hashlib
import logging
import re
import secrets
from dataclasses import dataclass

from anemo_domain.store import database, uid
from psycopg import Connection
from psycopg.rows import DictRow

logger = logging.getLogger(__name__)

BOOTSTRAP_MAX_AGE = 60 * 60
INVITE_MAX_AGE = 24 * 60 * 60
SESSION_MAX_AGE = 24 * 60 * 60
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 256
USERNAME_PATTERN = re.compile(r"[a-zA-Z0-9._-]{3,64}")
TOKEN_PATTERN = re.compile(r"[a-zA-Z0-9_-]{43}")


@dataclass(frozen=True, slots=True)
class User:
    id: str
    username: str
    role: str


class AuthProblem(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _token_digest(token: str | None) -> bytes | None:
    if token is not None and TOKEN_PATTERN.fullmatch(token):
        return hashlib.sha256(token.encode("ascii")).digest()
    return None


def _password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**15,
        r=8,
        p=3,
        maxmem=64 * 1024 * 1024,
        dklen=32,
    )


def _account_credentials(username: str, password: str) -> tuple[str, bytes, bytes]:
    username = username.strip()
    if not USERNAME_PATTERN.fullmatch(username):
        raise AuthProblem(400, "Use 3 to 64 letters, numbers, dots, underscores, or hyphens for the username.")
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise AuthProblem(400, f"Use {PASSWORD_MIN_LENGTH} to {PASSWORD_MAX_LENGTH} characters for the password.")
    salt = secrets.token_bytes(16)
    return username.lower(), salt, _password_hash(password, salt)


def _bootstrap_required(db: Connection[DictRow]) -> bool:
    return db.execute("SELECT id FROM studio_users LIMIT 1").fetchone() is None


def initialize_auth() -> str | None:
    with database(write=True) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS studio_users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
                password_salt BYTEA NOT NULL,
                password_hash BYTEA NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS studio_users_single_admin
                ON studio_users (role) WHERE role = 'admin';
            CREATE TABLE IF NOT EXISTS studio_setup_token (
                singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),
                digest BYTEA NOT NULL,
                expires_at TIMESTAMPTZ NOT NULL
            );
            CREATE TABLE IF NOT EXISTS studio_sessions (
                digest BYTEA PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES studio_users(id) ON DELETE CASCADE,
                expires_at TIMESTAMPTZ NOT NULL
            );
            CREATE TABLE IF NOT EXISTS studio_invitations (
                digest BYTEA PRIMARY KEY,
                issuer_id TEXT NOT NULL REFERENCES studio_users(id) ON DELETE CASCADE,
                expires_at TIMESTAMPTZ NOT NULL
            );
            """)
        if not _bootstrap_required(db):
            return None

        # Another process can already have issued a token and logged it.
        db.execute("DELETE FROM studio_setup_token WHERE expires_at <= CURRENT_TIMESTAMP")
        token = secrets.token_urlsafe(32)
        created = db.execute(
            """INSERT INTO studio_setup_token (digest, expires_at)
               VALUES (%s, CURRENT_TIMESTAMP + make_interval(secs => %s))
               ON CONFLICT (singleton) DO NOTHING RETURNING singleton""",
            (_token_digest(token), BOOTSTRAP_MAX_AGE),
        ).fetchone()
        return token if created is not None else None


def bootstrap_required() -> bool:
    with database() as db:
        return _bootstrap_required(db)


def validate_setup_token(token: str) -> bool:
    digest = _token_digest(token)
    if digest is None:
        return False
    with database() as db:
        return db.execute(
            """SELECT 1 FROM studio_setup_token
               WHERE digest = %s AND expires_at > CURRENT_TIMESTAMP
                   AND NOT EXISTS (SELECT 1 FROM studio_users)""",
            (digest,),
        ).fetchone() is not None


def _new_session(db: Connection[DictRow], user_id: str) -> str:
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM studio_sessions WHERE expires_at <= CURRENT_TIMESTAMP")
    db.execute(
        """INSERT INTO studio_sessions (digest, user_id, expires_at)
           VALUES (%s, %s, CURRENT_TIMESTAMP + make_interval(secs => %s))""",
        (_token_digest(token), user_id, SESSION_MAX_AGE),
    )
    return token


def create_admin(token: str, username: str, password: str) -> str:
    if not validate_setup_token(token):
        raise AuthProblem(403, "The setup token is invalid or has expired.")
    username, salt, password_hash = _account_credentials(username, password)
    user_id = uid()
    with database(write=True) as db:
        claimed = db.execute(
            """DELETE FROM studio_setup_token
               WHERE digest = %s AND expires_at > CURRENT_TIMESTAMP
                   AND NOT EXISTS (SELECT 1 FROM studio_users)
               RETURNING singleton""",
            (_token_digest(token),),
        ).fetchone()
        if claimed is None:
            raise AuthProblem(403, "The setup token is invalid or has expired.")
        db.execute(
            """INSERT INTO studio_users (id, username, role, password_salt, password_hash)
               VALUES (%s, %s, 'admin', %s, %s)""",
            (user_id, username, salt, password_hash),
        )
        session = _new_session(db, user_id)
    logger.info("Studio administrator created user_id=%s", user_id)
    return session


def issue_invitation(issuer_id: str) -> str:
    token = secrets.token_urlsafe(32)
    with database(write=True) as db:
        issued = db.execute(
            """INSERT INTO studio_invitations (digest, issuer_id, expires_at)
               SELECT %s, id, statement_timestamp() + make_interval(secs => %s)
               FROM studio_users WHERE id = %s AND role = 'admin'
               RETURNING issuer_id""",
            (_token_digest(token), INVITE_MAX_AGE, issuer_id),
        ).fetchone()
        if issued is None:
            raise AuthProblem(403, "Only the administrator can create invitations.")
        db.execute("DELETE FROM studio_invitations WHERE expires_at <= statement_timestamp()")
    logger.info("Studio invitation issued issuer_id=%s", issuer_id)
    return token


def validate_invitation(token: str) -> bool:
    digest = _token_digest(token)
    if digest is None:
        return False
    with database() as db:
        return db.execute(
            """SELECT 1 FROM studio_invitations
               WHERE digest = %s AND expires_at > statement_timestamp()""",
            (digest,),
        ).fetchone() is not None


def redeem_invitation(token: str, username: str, password: str) -> str:
    if not validate_invitation(token):
        raise AuthProblem(403, "The invitation is invalid, expired, or already used.")
    username, salt, password_hash = _account_credentials(username, password)
    user_id = uid()
    with database(write=True) as db:
        claimed = db.execute(
            """DELETE FROM studio_invitations
               WHERE digest = %s AND expires_at > statement_timestamp()
               RETURNING issuer_id""",
            (_token_digest(token),),
        ).fetchone()
        if claimed is None:
            raise AuthProblem(403, "The invitation is invalid, expired, or already used.")
        created = db.execute(
            """INSERT INTO studio_users (id, username, role, password_salt, password_hash)
               VALUES (%s, %s, 'member', %s, %s)
               ON CONFLICT (username) DO NOTHING RETURNING id""",
            (user_id, username, salt, password_hash),
        ).fetchone()
        if created is None:
            raise AuthProblem(409, "That username is already taken.")
        session = _new_session(db, user_id)
    logger.info("Studio invitation redeemed issuer_id=%s user_id=%s", claimed["issuer_id"], user_id)
    return session


def login(username: str, password: str) -> str | None:
    username = username.strip()
    if not USERNAME_PATTERN.fullmatch(username) or len(password) > PASSWORD_MAX_LENGTH:
        return None
    with database() as db:
        user = db.execute(
            "SELECT id, password_salt, password_hash FROM studio_users WHERE username = %s",
            (username.lower(),),
        ).fetchone()

    # Pay the same hashing cost for a well-formed username that doesn't exist.
    salt = user["password_salt"] if user is not None else bytes(16)
    expected = user["password_hash"] if user is not None else bytes(32)
    matches = secrets.compare_digest(_password_hash(password, salt), expected)
    if user is None or not matches:
        return None
    with database(write=True) as db:
        session = _new_session(db, user["id"])
    logger.info("Studio sign-in succeeded user_id=%s", user["id"])
    return session


def get_user(token: str | None) -> User | None:
    digest = _token_digest(token)
    if digest is None:
        return None
    with database() as db:
        user = db.execute(
            """SELECT studio_users.id, studio_users.username, studio_users.role
               FROM studio_sessions JOIN studio_users ON studio_users.id = studio_sessions.user_id
               WHERE studio_sessions.digest = %s AND studio_sessions.expires_at > CURRENT_TIMESTAMP""",
            (digest,),
        ).fetchone()
    return User(**user) if user is not None else None


def revoke_session(token: str | None) -> None:
    digest = _token_digest(token)
    if digest is None:
        return
    with database(write=True) as db:
        session = db.execute(
            "DELETE FROM studio_sessions WHERE digest = %s RETURNING user_id",
            (digest,),
        ).fetchone()
    if session is not None:
        logger.info("Studio session revoked user_id=%s", session["user_id"])
