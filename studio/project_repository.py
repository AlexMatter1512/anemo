import json
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from psycopg import IsolationLevel
from psycopg.rows import DictRow, dict_row

import azure_storage
from model_catalog import BUILTIN_IDS, BUILTIN_MODELS, MEGAFISH_ID, default_analysis_scope

DEFAULT_DATABASE_URL = "postgresql://anemo:anemo@127.0.0.1:5432/anemo"
logger = logging.getLogger(__name__)


class ProjectProblem(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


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
            CREATE TABLE IF NOT EXISTS models (
                id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, name TEXT, checkpoint TEXT,
                classes TEXT, parent_model_id TEXT, dataset_ids TEXT, metrics TEXT, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS datasets (
                id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, video_id TEXT REFERENCES videos,
                name TEXT, snapshot TEXT, frame_count INTEGER, created_at TEXT
            );
            CREATE INDEX IF NOT EXISTS pending_jobs ON jobs (dispatched, status);
            CREATE INDEX IF NOT EXISTS jobs_by_project ON jobs (project_id, created_at DESC NULLS LAST, id DESC);
            CREATE INDEX IF NOT EXISTS videos_by_project ON videos (project_id, created_at DESC NULLS LAST, id DESC);
            CREATE INDEX IF NOT EXISTS import_jobs_by_video ON jobs (video_id, created_at DESC NULLS LAST, id DESC)
                WHERE kind = 'import';
            CREATE TABLE IF NOT EXISTS cancellations (workflow_id TEXT PRIMARY KEY);
            ALTER TABLE cancellations ADD COLUMN IF NOT EXISTS delivery_id UUID NOT NULL DEFAULT gen_random_uuid();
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
        return _project_videos(db, project_id)


def _project_videos(db: psycopg.Connection[DictRow], project_id: str) -> list[DictRow]:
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


def _project_model(row: DictRow) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "classes": json.loads(row["classes"] or "[]"),
        "parent_model_id": row["parent_model_id"],
        "dataset_ids": json.loads(row["dataset_ids"] or "[]"),
        "metrics": json.loads(row["metrics"] or "{}"),
        "created_at": row["created_at"],
        "origin": "imported" if (row["checkpoint"] or "").startswith("models/imports/") else "trained",
        "group": "custom",
        "format": "pt",
    }


def public_job(row: DictRow, *, read_progress: bool = True) -> dict:
    fields = ("id", "project_id", "video_id", "model_id", "kind", "status", "error", "created_at")
    result = {field: row[field] for field in fields}
    if row["kind"] in ("fish_detect", "fish_identify", "fish_identify_track", "fish_sam", "fish_motion", "fish_search"):
        params = json.loads(row["params"])
        result["build_id"] = params["build_id"]
        if row["kind"] == "fish_identify_track":
            result["track_id"] = params["track_id"]
    status = row["status"]
    result.update(
        progress=1 if status == "completed" else 0,
        message={
            "queued": "Waiting for a worker", "running": "Processing", "completed": "Completed",
            "failed": "Failed", "cancelled": "Cancelled",
        }.get(status, "Status unknown"),
    )
    if read_progress and status in ("queued", "running") and os.environ.get("AZURE_STORAGE_CONNECTION_STRING"):
        key = f"jobs/{row['id']}/{row['generation']}/progress.json"
        try:
            progress = json.loads(azure_storage.read_blob(key))
            if progress["status"] in ("queued", "running"):
                result.update(
                    progress=progress["progress"], message=progress["message"],
                    status=progress["status"], step=progress.get("step"),
                )
        except FileNotFoundError:
            pass
        except (azure_storage.StorageError, ValueError, TypeError, KeyError) as error:
            logger.warning("Job progress unavailable job_id=%s generation=%s error_type=%s",
                           row["id"], row["generation"], type(error).__name__)
    return result


def project_detail(project_id: str) -> dict:
    with database() as db:
        project = db.execute("SELECT id, name, created_at FROM projects WHERE id=%s", (project_id,)).fetchone()
        if project is None:
            raise ProjectProblem(404, "Project does not exist.")
        videos = _project_videos(db, project_id)
        classes = db.execute(
            "SELECT id, name FROM classes WHERE project_id=%s ORDER BY name, id", (project_id,),
        ).fetchall()
        datasets = db.execute(
            """SELECT id, video_id, name, created_at, frame_count
               FROM datasets WHERE project_id=%s ORDER BY created_at DESC NULLS LAST, id DESC""",
            (project_id,),
        ).fetchall()
        models = db.execute(
            """SELECT id, name, checkpoint, classes, parent_model_id, dataset_ids, metrics, created_at
               FROM models WHERE project_id=%s ORDER BY created_at DESC NULLS LAST, id DESC""",
            (project_id,),
        ).fetchall()
        jobs = db.execute(
            "SELECT * FROM jobs WHERE project_id=%s ORDER BY created_at DESC NULLS LAST, id DESC",
            (project_id,),
        ).fetchall()

    views = [public_job(job) for job in jobs]
    runs = []
    for job, view in zip(jobs, views, strict=True):
        if job["kind"] == "analysis":
            params = json.loads(job["params"])
            runs.append({**view, "confidence": params["confidence"], "class_scope": (
                params.get("class_scope") or default_analysis_scope(job["model_id"])
            )})
    return {
        **project, "videos": videos, "models": [*BUILTIN_MODELS, *map(_project_model, models)],
        "jobs": views, "runs": runs, "classes": classes, "datasets": datasets, "fish_builds": [],
    }


def get_video_media(video_id: str) -> DictRow | None:
    with database() as db:
        return db.execute(
            "SELECT media_key, status, frame_count FROM videos WHERE id=%s",
            (video_id,),
        ).fetchone()


def _analysis_checkpoints(
    db: psycopg.Connection[DictRow], project_id: str, model_id: str, scope: str,
) -> list[str | None]:
    selected = []
    visited = set()
    while True:
        if model_id in visited:
            raise ProjectProblem(409, "This model has a cycle in its training history.")
        visited.add(model_id)
        if model_id == MEGAFISH_ID:
            if selected:
                raise ProjectProblem(409, "An ONNX detector cannot be a fine-tuning parent.")
            return [None]
        if model_id in BUILTIN_IDS:
            return [*selected, f"models/{model_id}.pt"]

        model = db.execute(
            "SELECT checkpoint, parent_model_id FROM models WHERE id=%s AND project_id=%s",
            (model_id, project_id),
        ).fetchone()
        if model is None:
            raise ProjectProblem(404, "Model does not exist in this project.")
        checkpoint = model["checkpoint"]
        if not checkpoint:
            raise ProjectProblem(409, "The model has no detector checkpoint.")
        selected.append(checkpoint)
        parent = model["parent_model_id"]
        if scope == "dataset" or (parent is None and checkpoint.startswith("models/imports/")):
            return selected
        if not parent:
            raise ProjectProblem(409, "The parent checkpoint is missing from this model's training history.")
        model_id = parent


def create_analysis(video_id: str, model_id: str, confidence: float, scope: str | None) -> DictRow:
    with database(write=True) as db:
        video = db.execute(
            "SELECT project_id, media_key, status FROM videos WHERE id=%s", (video_id,)
        ).fetchone()
        if video is None:
            raise ProjectProblem(404, "Video does not exist.")
        if video["status"] != "ready" or not video["media_key"]:
            raise ProjectProblem(409, "Video preparation must finish first.")
        scope = scope or default_analysis_scope(model_id)
        if model_id in BUILTIN_IDS and scope == "dataset":
            raise ProjectProblem(422, "Dataset classes are available for fine-tuned models.")
        selected, *ancestors = _analysis_checkpoints(db, video["project_id"], model_id, scope)
        params = {
            "media": video["media_key"], "checkpoint": selected, "confidence": confidence,
            "ancestor_checkpoints": ancestors, "class_scope": scope,
        }
        return db.execute(
            """
            INSERT INTO jobs (id, project_id, video_id, model_id, kind, status, params, created_at)
            VALUES (%s, %s, %s, %s, 'analysis', 'queued', %s, %s) RETURNING *
            """,
            (uuid4().hex, video["project_id"], video_id, model_id, json.dumps(params), datetime.now(UTC).isoformat()),
        ).fetchone()


def analysis_results_key(run_id: str) -> str:
    with database() as db:
        row = db.execute("SELECT kind, status, result_key FROM jobs WHERE id=%s", (run_id,)).fetchone()
    if row is None:
        raise ProjectProblem(404, "Analysis run does not exist.")
    if row["kind"] != "analysis" or row["status"] != "completed" or not row["result_key"]:
        raise ProjectProblem(409, "Analysis results are not available.")
    return f"{row['result_key']}/results.json"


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
