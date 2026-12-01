"""Project metadata and immutable artifact references for the local control plane."""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import IsolationLevel
from psycopg.rows import dict_row

from . import azure_storage
from .job_routing import roles_for_job

logger = logging.getLogger(__name__)

DEFAULT_STUDIO_HOME = Path(__file__).resolve().parents[3] / ".studio"
DEFAULT_DATABASE_URL = "postgresql://anemo:anemo@127.0.0.1:5432/anemo"


class ArtifactUnavailable(RuntimeError):
    pass


class ArtifactMissing(FileNotFoundError):
    pass


def uid():
    return uuid4().hex


def now():
    return datetime.now(UTC).isoformat()


def root():
    return Path(os.environ.get("STUDIO_HOME") or DEFAULT_STUDIO_HOME).resolve()


def artifact(key: str) -> Path:
    relative = Path(key)
    if relative.is_absolute():
        raise ValueError("Invalid artifact key")
    base = Path(os.environ.get("STUDIO_ARTIFACT_ROOT") or root()).resolve()
    try:
        path = (base / relative).resolve()
    except (RuntimeError, ValueError) as exc:
        raise ValueError("Invalid artifact key") from exc
    if path == base or not path.is_relative_to(base):
        raise ValueError("Invalid artifact key")
    return path


def read_json(key):
    connection = azure_storage.connection_string()
    if connection:
        try:
            return azure_storage.read_json(key, connection=connection)
        except FileNotFoundError:
            raise ArtifactMissing("The artifact does not exist.") from None
        except (OSError, ValueError):
            raise ArtifactUnavailable("Could not read the artifact from storage.") from None
    return json.loads(artifact(key).read_text())


def write_json(key, value):
    connection = azure_storage.connection_string()
    if connection:
        try:
            azure_storage.write_json(key, value, connection=connection)
        except (OSError, ValueError):
            raise ArtifactUnavailable("Could not save the artifact to storage.") from None
        return
    path = artifact(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{uid()}.tmp")
    temp.write_text(json.dumps(value, separators=(",", ":"), allow_nan=False))
    temp.replace(path)


@contextmanager
def database(*, write=False):
    url = os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL
    with psycopg.connect(url, connect_timeout=20, row_factory=dict_row) as conn:
        conn.isolation_level = IsolationLevel.READ_COMMITTED if write else IsolationLevel.REPEATABLE_READ
        conn.read_only = not write
        conn.execute("SET LOCAL lock_timeout = '20s'")
        if write:
            # Share the write lock with Studio so generation checks and updates stay atomic.
            conn.execute("SELECT pg_advisory_xact_lock(3468551)")
        yield conn


def init():
    with database(write=True) as db:
        db.execute("""
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT);
        CREATE TABLE IF NOT EXISTS classes(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, name TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS classes_by_project_name ON classes
            (project_id, (translate(name, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')) COLLATE "C");
        CREATE TABLE IF NOT EXISTS videos(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, name TEXT,
            source_key TEXT, source_hash TEXT, media_key TEXT, status TEXT, width INTEGER, height INTEGER,
            frame_count INTEGER, duration DOUBLE PRECISION, created_at TEXT);
        CREATE TABLE IF NOT EXISTS annotations(video_id TEXT PRIMARY KEY REFERENCES videos, revision INTEGER, document TEXT,
            masks_key TEXT, tracked_revision INTEGER, active_track TEXT);
        CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, video_id TEXT REFERENCES videos,
            name TEXT, snapshot TEXT, frame_count INTEGER, created_at TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, video_id TEXT REFERENCES videos,
            model_id TEXT, kind TEXT, status TEXT, params TEXT, generation INTEGER DEFAULT 1, dispatched INTEGER DEFAULT 0,
            result_key TEXT, error TEXT, created_at TEXT);
        ALTER TABLE jobs ADD COLUMN IF NOT EXISTS user_id TEXT;
        CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, name TEXT, checkpoint TEXT,
            classes TEXT, parent_model_id TEXT, dataset_ids TEXT, metrics TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS cancellations(workflow_id TEXT PRIMARY KEY);
        ALTER TABLE cancellations ADD COLUMN IF NOT EXISTS delivery_id UUID NOT NULL DEFAULT gen_random_uuid();
        CREATE TABLE IF NOT EXISTS fish_builds(
            id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects, video_id TEXT NOT NULL REFERENCES videos,
            name TEXT NOT NULL, settings TEXT NOT NULL, status TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
            job_id TEXT REFERENCES jobs, tracks_key TEXT, species_key TEXT, selections TEXT NOT NULL DEFAULT '{}',
            crop_sources TEXT NOT NULL DEFAULT '{}',
            decisions TEXT NOT NULL DEFAULT '{}', dataset_id TEXT REFERENCES datasets, message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS fish_builds_by_project ON fish_builds(project_id,created_at);
        CREATE TABLE IF NOT EXISTS fish_track_identifications(
            build_id TEXT NOT NULL REFERENCES fish_builds, track_id TEXT NOT NULL,
            job_id TEXT NOT NULL REFERENCES jobs, evidence TEXT NOT NULL,
            PRIMARY KEY(build_id,track_id));
        CREATE INDEX IF NOT EXISTS pending_jobs ON jobs(dispatched,status);
        CREATE INDEX IF NOT EXISTS jobs_by_project ON jobs (project_id, created_at DESC NULLS LAST, id DESC);
        CREATE INDEX IF NOT EXISTS jobs_by_user ON jobs (user_id, created_at DESC NULLS LAST, id DESC);
        CREATE INDEX IF NOT EXISTS videos_by_project ON videos (project_id, created_at DESC NULLS LAST, id DESC);
        CREATE INDEX IF NOT EXISTS import_jobs_by_video ON jobs (video_id, created_at DESC NULLS LAST, id DESC)
            WHERE kind = 'import';
        """)


class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


def one(db, table, row_id):
    if table not in {"projects", "videos", "datasets", "jobs", "models", "fish_builds"}:
        raise ValueError(table)
    row = db.execute(f"SELECT * FROM {table} WHERE id=%s", (row_id,)).fetchone()
    if row is None:
        raise Problem(404, f"{table.capitalize()} entry does not exist")
    return row


def rows(db, query, args=()):
    return db.execute(query, args).fetchall()


def add_job(db, project, kind, params, video=None, model=None, *, user_id):
    job_id = uid()
    db.execute(
        """INSERT INTO jobs(id,project_id,video_id,model_id,kind,status,params,created_at,user_id)
        VALUES (%s,%s,%s,%s,%s,'queued',%s,%s,%s)""",
        (job_id, project, video, model, kind, json.dumps(params), now(), user_id),
    )
    return one(db, "jobs", job_id)


def job_view(row: dict, *, read_progress: bool = True) -> dict:
    fields = ("id", "project_id", "video_id", "model_id", "kind", "status", "error", "created_at")
    result = {field: row[field] for field in fields}
    result["user_id"] = row.get("user_id")
    kind = row["kind"]
    params = {}
    if kind in ("fish_detect", "fish_identify", "fish_identify_track", "fish_sam", "fish_motion", "fish_search"):
        params = json.loads(row["params"])
        result["build_id"] = params["build_id"]
        if kind == "fish_identify_track":
            result["track_id"] = params["track_id"]
    status = row["status"]
    result.update(
        progress=1 if status == "completed" else 0,
        message={
            "queued": "Queued", "running": "Processing", "completed": "Completed",
            "failed": "Failed", "cancelled": "Cancelled",
        }.get(status, "Status unknown"),
    )
    if read_progress and status in ("queued", "running"):
        key = f"jobs/{row['id']}/{row['generation']}/progress.json"
        try:
            connection = azure_storage.connection_string()
            progress = azure_storage.read_json(key, connection=connection) if connection else read_json(key)
            if progress["status"] in ("queued", "running"):
                result.update(
                    progress=progress["progress"], message=progress["message"],
                    status=progress["status"], step=progress.get("step"),
                )
                if kind == "train" and progress["status"] == "queued":
                    result.update(step="train", message="Dataset ready")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError) as error:
            logger.warning("Job progress unavailable job_id=%s generation=%s error_type=%s",
                           row["id"], row["generation"], type(error).__name__)
    result["worker_roles"] = roles_for_job(kind, params, result.get("step"))
    return result


def workflow_id(job):
    return f"studio-{job['id']}-{job['generation']}"


COCO = (
    "person|bicycle|car|motorcycle|airplane|bus|train|truck|boat|traffic light|fire hydrant|stop sign|parking meter|"
    "bench|bird|cat|dog|horse|sheep|cow|elephant|bear|zebra|giraffe|backpack|umbrella|handbag|tie|suitcase|"
    "frisbee|skis|snowboard|sports ball|kite|baseball bat|baseball glove|skateboard|surfboard|tennis racket|"
    "bottle|wine glass|cup|fork|knife|spoon|bowl|banana|apple|sandwich|orange|broccoli|carrot|hot dog|pizza|"
    "donut|cake|chair|couch|potted plant|bed|dining table|toilet|tv|laptop|mouse|remote|keyboard|cell phone|"
    "microwave|oven|toaster|sink|refrigerator|book|clock|vase|scissors|teddy bear|hair drier|toothbrush"
).split("|")
MEGAFISH_ID = "fathomnet-megafish-yolov5s-640"
MEGAFISH_NAME = "FathomNet MegaFishDetector (YOLOv5s)"
BUILTINS = [
    {
        "id": f"yolo26{s}",
        "name": f"YOLO26 {name}",
        "classes": COCO,
        "parent_model_id": None,
        "origin": "builtin",
        "group": "base",
        "format": "pt",
        "dataset_ids": [],
        "metrics": {},
    }
    for s, name in [("n", "Nano"), ("s", "Small")]
] + [{
    "id": MEGAFISH_ID, "name": MEGAFISH_NAME, "classes": ["fish"],
    "origin": "builtin", "group": "detection", "format": "onnx",
    "parent_model_id": None, "dataset_ids": [], "metrics": {},
}]


BUILTIN_IDS = frozenset(model["id"] for model in BUILTINS)


def detector_record(db, project, model):
    if model in BUILTIN_IDS:
        entry = next(m for m in BUILTINS if m["id"] == model)
        # MegaFish uses its pinned ONNX asset cache, outside the .pt artifact registry.
        return {**entry, "checkpoint": None if model == MEGAFISH_ID else f"models/{model}.pt"}
    row = one(db, "models", model)
    if row["project_id"] != project:
        raise Problem(404, "Model is outside this project")
    return row


def checkpoint(db, project, model):
    key = detector_record(db, project, model)["checkpoint"]
    if not key or not key.lower().endswith(".pt"):
        raise Problem(422, "Fine-tuning requires a YOLO .pt checkpoint.")
    return key


def analysis_checkpoints(db, project, model, scope):
    """Freeze the selected weights and, in all-class mode, their full ancestry."""
    resolved = []
    visited = set()
    while True:
        if model in visited:
            raise Problem(409, "This model has a cycle in its training history")
        visited.add(model)
        if model == MEGAFISH_ID and resolved:
            raise Problem(409, "An ONNX detector cannot be a fine-tuning parent.")
        entry = detector_record(db, project, model)
        resolved.append(entry["checkpoint"])
        if scope == "dataset" or model in BUILTIN_IDS:
            return resolved
        if entry["parent_model_id"] is None and entry["checkpoint"].startswith("models/imports/"):
            return resolved
        model = entry["parent_model_id"]
        if not model:
            raise Problem(409, "The parent checkpoint is missing from this model’s training history")
