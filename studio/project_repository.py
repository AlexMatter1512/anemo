import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

DEFAULT_STUDIO_HOME = Path(__file__).resolve().parents[1] / ".studio"
PROJECTS_DB = Path(os.environ.get("STUDIO_HOME", str(DEFAULT_STUDIO_HOME))) / "projects.sqlite3"


@contextmanager
def _database() -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(PROJECTS_DB, timeout=20)) as db, db:
        db.row_factory = sqlite3.Row
        yield db


def initialize_database() -> None:
    PROJECTS_DB.parent.mkdir(parents=True, exist_ok=True)
    with _database() as db:
        db.execute("PRAGMA journal_mode=WAL")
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
        rows = db.execute("SELECT id, name, created_at FROM projects ORDER BY created_at DESC").fetchall()
    return [dict(row) for row in rows]


def create_project(name: str) -> dict[str, str]:
    project = {
        "id": uuid4().hex,
        "name": name,
        "created_at": datetime.now(UTC).isoformat(),
    }
    with _database() as db:
        db.execute(
            "INSERT INTO projects (id, name, created_at) VALUES (:id, :name, :created_at)",
            project,
        )
    return project
