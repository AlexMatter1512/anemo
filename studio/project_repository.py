import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from psycopg import IsolationLevel
from psycopg.rows import DictRow, dict_row

DEFAULT_DATABASE_URL = "postgresql://anemo:anemo@127.0.0.1:5432/anemo"


@contextmanager
def database(*, write: bool = False) -> Iterator[psycopg.Connection[DictRow]]:
    with psycopg.connect(
        os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL,
        connect_timeout=20,
        row_factory=dict_row,
    ) as db:
        db.isolation_level = IsolationLevel.READ_COMMITTED if write else IsolationLevel.REPEATABLE_READ
        db.read_only = not write
        db.execute("SET LOCAL lock_timeout = '20s'")
        if write:
            db.execute("SELECT pg_advisory_xact_lock(3468551)")
        yield db


def initialize_database() -> None:
    with database(write=True) as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS videos (
                id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, name TEXT,
                source_key TEXT, source_hash TEXT, media_key TEXT, status TEXT,
                width INTEGER, height INTEGER, frame_count INTEGER, duration DOUBLE PRECISION, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS annotations (
                video_id TEXT PRIMARY KEY REFERENCES videos, revision INTEGER, document TEXT,
                masks_key TEXT, tracked_revision INTEGER, active_track TEXT
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, video_id TEXT REFERENCES videos,
                model_id TEXT, kind TEXT, status TEXT, params TEXT, generation INTEGER DEFAULT 1,
                dispatched INTEGER DEFAULT 0, result_key TEXT, error TEXT, created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS pending_jobs ON jobs (dispatched, status);
            CREATE INDEX IF NOT EXISTS videos_by_project ON videos (project_id, created_at DESC NULLS LAST, id DESC);
            CREATE INDEX IF NOT EXISTS import_jobs_by_video ON jobs (video_id, created_at DESC NULLS LAST, id DESC)
                WHERE kind = 'import';
            """
        )


def list_projects() -> list[dict[str, str]]:
    with database() as db:
        return db.execute(
            "SELECT id, name, created_at FROM projects ORDER BY created_at DESC NULLS LAST"
        ).fetchall()


def create_project(name: str) -> dict[str, str]:
    project = {
        "id": uuid4().hex,
        "name": name,
        "created_at": datetime.now(UTC).isoformat(),
    }
    with database(write=True) as db:
        db.execute(
            "INSERT INTO projects (id, name, created_at) VALUES (%(id)s, %(name)s, %(created_at)s)",
            project,
        )
    return project


def project_exists(project_id: str) -> bool:
    with database() as db:
        return db.execute("SELECT 1 FROM projects WHERE id=%s", (project_id,)).fetchone() is not None


def list_videos(project_id: str) -> list[DictRow] | None:
    with database() as db:
        if db.execute("SELECT 1 FROM projects WHERE id=%s", (project_id,)).fetchone() is None:
            return None
        return db.execute(
            """
            SELECT video.id, video.project_id, video.name, video.status, video.width, video.height,
                   video.frame_count, video.duration, video.created_at, import_job.id AS job_id, import_job.error
            FROM videos AS video
            LEFT JOIN LATERAL (
                SELECT id, error FROM jobs
                WHERE video_id=video.id AND project_id=video.project_id AND kind='import'
                ORDER BY created_at DESC NULLS LAST, id DESC LIMIT 1
            ) AS import_job ON TRUE
            WHERE video.project_id=%s
            ORDER BY video.created_at DESC NULLS LAST, video.id DESC
            """,
            (project_id,),
        ).fetchall()


def get_video_media(video_id: str) -> DictRow | None:
    with database() as db:
        return db.execute(
            "SELECT media_key, status, frame_count FROM videos WHERE id=%s",
            (video_id,),
        ).fetchone()


def create_video_import(project_id: str, video_id: str, name: str, source_key: str, source_hash: str) -> DictRow:
    created_at = datetime.now(UTC).isoformat()
    job_id = uuid4().hex
    with database(write=True) as db:
        db.execute(
            """
            INSERT INTO videos (id, project_id, name, source_key, source_hash, status, created_at)
            VALUES (%s, %s, %s, %s, %s, 'processing', %s)
            """,
            (video_id, project_id, name, source_key, source_hash, created_at),
        )
        db.execute(
            "INSERT INTO annotations (video_id, revision, document) VALUES (%s, 0, %s)",
            (video_id, json.dumps({"objects": [], "prompts": [], "reviews": []})),
        )
        db.execute(
            """
            INSERT INTO jobs (id, project_id, video_id, kind, status, params, created_at)
            VALUES (%s, %s, %s, 'import', 'queued', %s, %s)
            """,
            (job_id, project_id, video_id, json.dumps({"source": source_key}), created_at),
        )
    return {
        "id": video_id,
        "project_id": project_id,
        "name": name,
        "status": "processing",
        "created_at": created_at,
        "job_id": job_id,
    }


def source_is_referenced(key: str) -> bool:
    # Take the same lock as the creating transaction so even an uncertain COMMIT has settled.
    with database(write=True) as db:
        return db.execute("SELECT 1 FROM videos WHERE source_key=%s LIMIT 1", (key,)).fetchone() is not None
