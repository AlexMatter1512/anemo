import os
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from psycopg.rows import DictRow, dict_row

DEFAULT_DATABASE_URL = "postgresql://anemo:anemo@127.0.0.1:5432/anemo"


def _database() -> psycopg.Connection[DictRow]:
    return psycopg.connect(
        os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL,
        connect_timeout=20,
        row_factory=dict_row,
    )


def initialize_database() -> None:
    with _database() as db:
        db.execute("SET LOCAL lock_timeout = '20s'")
        db.execute("SELECT pg_advisory_xact_lock(3468551)")
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT
            )
            """
        )


def list_projects() -> list[dict[str, str]]:
    with _database() as db:
        return db.execute(
            "SELECT id, name, created_at FROM projects ORDER BY created_at DESC NULLS LAST"
        ).fetchall()


def create_project(name: str) -> dict[str, str]:
    project = {
        "id": uuid4().hex,
        "name": name,
        "created_at": datetime.now(UTC).isoformat(),
    }
    with _database() as db:
        db.execute(
            "INSERT INTO projects (id, name, created_at) VALUES (%(id)s, %(name)s, %(created_at)s)",
            project,
        )
    return project
