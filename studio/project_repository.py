import json
from datetime import UTC, datetime
from functools import lru_cache
from uuid import uuid4

import psycopg
from anemo_domain import fish_builder
from anemo_domain import store
from anemo_domain.store import Problem as ProjectProblem
from anemo_domain.store import database, init as initialize_database, job_view as public_job
from psycopg.rows import DictRow

from model_catalog import BUILTIN_IDS, BUILTIN_MODELS, MEGAFISH_ID, default_analysis_scope


_SAVED_VIDEO_RUNS = """
    SELECT video_id, bool_or(kind IN ('video_motion','fish_motion')) AS has_motion_analysis,
           bool_or(kind IN ('analysis','fish_detect','fish_search')) AS has_detection
    FROM jobs
    WHERE project_id=%(project_id)s AND video_id IS NOT NULL
      AND status='completed' AND result_key IS NOT NULL
    GROUP BY video_id
"""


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
        f"""
        WITH saved_runs AS ({_SAVED_VIDEO_RUNS})
        SELECT video.id, video.project_id, video.name, video.status, video.width, video.height,
               video.frame_count, video.duration, video.created_at, import_job.id AS job_id, import_job.error,
               COALESCE(saved_runs.has_motion_analysis, false) AS has_motion_analysis,
               COALESCE(saved_runs.has_detection, false) AS has_detection
        FROM videos AS video
        LEFT JOIN LATERAL (
            SELECT id, error FROM jobs
            WHERE video_id=video.id AND project_id=video.project_id AND kind='import'
            ORDER BY created_at DESC NULLS LAST, id DESC LIMIT 1
        ) AS import_job ON TRUE
        LEFT JOIN saved_runs ON saved_runs.video_id=video.id
        WHERE video.project_id=%(project_id)s
        ORDER BY video.created_at DESC NULLS LAST, video.id DESC
        """,
        {"project_id": project_id},
    ).fetchall()


def video_inventory(project_id: str, offset: int, limit: int) -> dict:
    with database() as db:
        return db.execute(
            f"""
            WITH saved_runs AS ({_SAVED_VIDEO_RUNS}),
                 listed AS (
                     SELECT video.id, video.name, video.status, video.frame_count, video.duration, video.created_at,
                            COALESCE(saved_runs.has_motion_analysis, false) AS has_motion_analysis
                     FROM videos AS video
                     LEFT JOIN saved_runs ON saved_runs.video_id=video.id
                     WHERE video.project_id=%(project_id)s
                 )
            SELECT count(*) AS total_videos,
                   count(*) FILTER (WHERE has_motion_analysis) AS videos_with_motion_analysis,
                   ARRAY(SELECT row_to_json(page) FROM (
                       SELECT id, name, status, frame_count, duration, has_motion_analysis
                       FROM listed ORDER BY created_at DESC NULLS LAST, id DESC
                       LIMIT %(limit)s OFFSET %(offset)s
                   ) AS page) AS videos
            FROM listed
            """,
            {"project_id": project_id, "limit": limit, "offset": offset},
        ).fetchone()


@lru_cache(maxsize=256)
def _trained_validation(checkpoint: str) -> dict | None:
    return store.read_json(checkpoint.rsplit("/", 1)[0] + "/summary.json").get("validation")


def _project_model(row: DictRow) -> dict:
    checkpoint = row["checkpoint"] or ""
    origin = "imported" if checkpoint.startswith("models/imports/") else "trained"
    validation = None
    if origin == "trained" and "/" in checkpoint:
        try:
            validation = _trained_validation(checkpoint)
        except (FileNotFoundError, store.ArtifactUnavailable):
            pass
    return {
        "id": row["id"],
        "name": row["name"],
        "classes": json.loads(row["classes"] or "[]"),
        "parent_model_id": row["parent_model_id"],
        "dataset_ids": json.loads(row["dataset_ids"] or "[]"),
        "metrics": json.loads(row["metrics"] or "{}"),
        "created_at": row["created_at"],
        "origin": origin,
        "validation": validation,
        "group": "custom",
        "format": "pt",
    }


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
            """SELECT id, video_id, name, created_at, frame_count, snapshot
               FROM datasets WHERE project_id=%s ORDER BY created_at DESC NULLS LAST, id DESC""",
            (project_id,),
        ).fetchall()
        builds = db.execute(
            "SELECT * FROM fish_builds WHERE project_id=%s ORDER BY created_at DESC, id DESC", (project_id,),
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
    for dataset in datasets:
        snapshot = dataset.pop("snapshot")
        if dataset["video_id"] is None:
            dataset["dataset_ids"] = store.read_json(snapshot)["dataset_ids"]
    runs = []
    for job, view in zip(jobs, views, strict=True):
        if job["kind"] == "analysis":
            params = json.loads(job["params"])
            runs.append({**view, "confidence": params["confidence"], "class_scope": (
                params.get("class_scope") or default_analysis_scope(job["model_id"])
            )})
    return {
        **project, "videos": videos, "models": [*BUILTIN_MODELS, *map(_project_model, models)],
        "jobs": views, "runs": runs, "classes": classes, "datasets": datasets,
        "fish_builds": [fish_builder.summary(build) for build in builds],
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


def create_analysis(video_id: str, model_id: str, confidence: float, scope: str | None, *, user_id: str) -> DictRow:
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
            INSERT INTO jobs (id, project_id, video_id, model_id, kind, status, params, created_at, user_id)
            VALUES (%s, %s, %s, %s, 'analysis', 'queued', %s, %s, %s) RETURNING *
            """,
            (uuid4().hex, video["project_id"], video_id, model_id, json.dumps(params), datetime.now(UTC).isoformat(),
             user_id),
        ).fetchone()


def analysis_results_key(run_id: str) -> str:
    with database() as db:
        row = db.execute("SELECT kind, status, result_key FROM jobs WHERE id=%s", (run_id,)).fetchone()
    if row is None:
        raise ProjectProblem(404, "Analysis run does not exist.")
    if row["kind"] != "analysis" or row["status"] != "completed" or not row["result_key"]:
        raise ProjectProblem(409, "Analysis results are not available.")
    return f"{row['result_key']}/results.json"


def _create_video_annotation(db: psycopg.Connection[DictRow], video_id: str) -> None:
    db.execute(
        "INSERT INTO annotations (video_id, revision, document) VALUES (%s, 0, %s)",
        (video_id, json.dumps({"objects": [], "prompts": [], "reviews": []})),
    )


def add_project_video(project_id: str, source_project_id: str, video_id: str) -> tuple[DictRow, bool]:
    if source_project_id == project_id:
        raise ProjectProblem(422, "Choose a video from another project.")
    with database(write=True) as db:
        if db.execute("SELECT 1 FROM projects WHERE id=%s", (project_id,)).fetchone() is None:
            raise ProjectProblem(404, "Project does not exist.")
        source = db.execute(
            "SELECT * FROM videos WHERE id=%s AND project_id=%s", (video_id, source_project_id),
        ).fetchone()
        if source is None:
            raise ProjectProblem(404, "Video does not exist in the source project.")
        if source["status"] != "ready" or not source["media_key"]:
            raise ProjectProblem(409, "Video preparation must finish before it can be added to another project.")

        # The repository write lock keeps concurrent adds of the same media idempotent.
        existing = db.execute(
            "SELECT * FROM videos WHERE project_id=%s AND media_key=%s LIMIT 1",
            (project_id, source["media_key"]),
        ).fetchone()
        if existing is not None:
            return existing, False

        new_id = uuid4().hex
        record = db.execute(
            """INSERT INTO videos (id, project_id, name, source_key, source_hash, media_key,
                                   status, width, height, frame_count, duration, created_at)
               VALUES (%(id)s, %(project_id)s, %(name)s, %(source_key)s, %(source_hash)s, %(media_key)s,
                       'ready', %(width)s, %(height)s, %(frame_count)s, %(duration)s, %(created_at)s)
               RETURNING *""",
            {**source, "id": new_id, "project_id": project_id, "created_at": datetime.now(UTC).isoformat()},
        ).fetchone()
        _create_video_annotation(db, new_id)
        return record, True


def create_video_import(
    project_id: str, video_id: str, name: str, source_key: str, source_hash: str, *, user_id: str,
) -> DictRow:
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
        _create_video_annotation(db, video_id)
        db.execute(
            """
            INSERT INTO jobs (id, project_id, video_id, kind, status, params, created_at, user_id)
            VALUES (%s, %s, %s, 'import', 'queued', %s, %s, %s)
            """,
            (job_id, project_id, video_id, json.dumps({"source": source_key}), created_at, user_id),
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
