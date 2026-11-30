"""Publish immutable snapshots of reviewed video annotations."""

import json
import logging
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.storage.blob import ContentSettings
from psycopg.rows import DictRow

import azure_storage
from project_repository import ProjectProblem, database

logger = logging.getLogger(__name__)


def _publication_state(
    db: psycopg.Connection[DictRow], video_id: str, revision: int,
) -> tuple[DictRow, list[DictRow]]:
    row = db.execute(
        """
        SELECT videos.id, videos.project_id, videos.status, videos.source_hash, videos.media_key,
               annotations.video_id, annotations.revision, annotations.document,
               annotations.masks_key, annotations.tracked_revision
        FROM videos LEFT JOIN annotations ON annotations.video_id=videos.id
        WHERE videos.id=%s
        """,
        (video_id,),
    ).fetchone()
    if row is None:
        raise ProjectProblem(404, "Video does not exist.")
    if row["status"] != "ready" or not row["media_key"]:
        raise ProjectProblem(409, "Video preparation must finish first.")
    if row["video_id"] is None:
        raise ProjectProblem(404, "Video does not exist.")
    if row["revision"] != revision:
        raise ProjectProblem(409, "Annotations changed. Reload this video before publishing.")
    classes = db.execute(
        "SELECT id, name FROM classes WHERE project_id=%s ORDER BY id", (row["project_id"],),
    ).fetchall()
    return row, classes


def _reviewed_frame_count(reviews: list[dict]) -> int:
    count = 0
    last_frame = -1
    for start, end in sorted((review["start"], review["end"]) for review in reviews):
        # Only the part strictly after previously covered frames contributes new frames.
        count += max(0, end - max(start, last_frame + 1) + 1)
        last_frame = max(last_frame, end)
    return count


def _upload_snapshot(key: str, snapshot: dict) -> None:
    try:
        data = json.dumps(snapshot, separators=(",", ":"), allow_nan=False).encode("utf-8")
        with azure_storage.blob_client(key) as blob:
            blob.upload_blob(
                data, overwrite=False, max_concurrency=1,
                content_settings=ContentSettings(content_type="application/json"),
            )
    except (AzureError, azure_storage.StorageError, OSError, ValueError):
        raise ProjectProblem(503, "Could not save the dataset snapshot to storage.") from None


def _discard_snapshot(dataset_id: str, key: str) -> None:
    try:
        with azure_storage.blob_client(key) as blob:
            blob.delete_blob()
    except ResourceNotFoundError:
        pass
    except (AzureError, azure_storage.StorageError, OSError, ValueError) as error:
        logger.warning("Dataset snapshot cleanup failed dataset_id=%s error_type=%s",
                       dataset_id, type(error).__name__)


def publish(video_id: str, name: str, revision: int) -> dict:
    with database() as db:
        row, classes = _publication_state(db, video_id, revision)
    document = json.loads(row["document"])
    if not document["reviews"]:
        raise ProjectProblem(422, "Mark at least one reviewed range before publishing.")
    if document["objects"] and row["tracked_revision"] != revision:
        raise ProjectProblem(409, "Propagate the current annotation revision before publishing it.")

    frame_count = _reviewed_frame_count(document["reviews"])
    dataset_id = uuid4().hex
    key = f"datasets/{dataset_id}/snapshot.json"
    snapshot = {
        "id": dataset_id,
        "source_hash": row["source_hash"],
        "media": row["media_key"],
        "annotation": document,
        "classes": classes,
        "masks_key": row["masks_key"],
        "revision": revision,
    }
    _upload_snapshot(key, snapshot)

    inserted = False
    try:
        with database(write=True) as db:
            if _publication_state(db, video_id, revision) != (row, classes):
                raise ProjectProblem(409, "Dataset inputs changed. Reload the video before publishing.")
            created_at = datetime.now(UTC).isoformat()
            db.execute(
                """
                INSERT INTO datasets (id, project_id, video_id, name, snapshot, frame_count, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (dataset_id, row["project_id"], video_id, name, key, frame_count, created_at),
            )
            inserted = True
    except Exception:
        if inserted:
            # A connection loss during COMMIT may leave a visible dataset referencing this key.
            logger.warning("Dataset snapshot retained after uncertain commit dataset_id=%s", dataset_id)
        else:
            _discard_snapshot(dataset_id, key)
        raise
    logger.info("Dataset published project_id=%s video_id=%s dataset_id=%s revision=%s frame_count=%s",
                row["project_id"], video_id, dataset_id, revision, frame_count)
    return {
        "id": dataset_id, "name": name, "video_id": video_id, "created_at": created_at, "frame_count": frame_count,
    }
