"""Publish and manage the catalog of immutable video datasets."""

import hashlib
import json
import logging
import os
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from urllib.parse import quote
from uuid import uuid4

import psycopg
from anemo_domain import azure_storage as artifact_store, datasets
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
        azure_storage.write_json(key, snapshot)
    except azure_storage.StorageError:
        raise ProjectProblem(503, "Could not save the dataset snapshot to storage.") from None


def _discard_snapshot(dataset_id: str, key: str) -> None:
    try:
        azure_storage.delete_blob(key)
    except azure_storage.StorageError as error:
        logger.warning("Dataset snapshot cleanup failed dataset_id=%s error_type=%s",
                       dataset_id, type(error).__name__)


def _save_entry(
    project_id: str, video_id: str | None, name: str, snapshot: dict, frame_count: int,
    verify_inputs: Callable[[psycopg.Connection[DictRow]], None],
) -> dict:
    dataset_id = snapshot["id"]
    key = f"datasets/{dataset_id}/snapshot.json"
    _upload_snapshot(key, snapshot)

    inserted = False
    try:
        with database(write=True) as db:
            verify_inputs(db)
            created_at = datetime.now(UTC).isoformat()
            db.execute(
                """
                INSERT INTO datasets (id, project_id, video_id, name, snapshot, frame_count, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (dataset_id, project_id, video_id, name, key, frame_count, created_at),
            )
            inserted = True
    except Exception:
        if inserted:
            # A connection loss during COMMIT may leave a visible dataset referencing this key.
            logger.warning("Dataset snapshot retained after uncertain commit dataset_id=%s", dataset_id)
        else:
            _discard_snapshot(dataset_id, key)
        raise
    return {
        "id": dataset_id, "name": name, "video_id": video_id, "created_at": created_at, "frame_count": frame_count,
    }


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
    snapshot = {
        "id": dataset_id,
        "source_hash": row["source_hash"],
        "media": row["media_key"],
        "annotation": document,
        "classes": classes,
        "masks_key": row["masks_key"],
        "revision": revision,
    }

    def verify_inputs(db: psycopg.Connection[DictRow]) -> None:
        if _publication_state(db, video_id, revision) != (row, classes):
            raise ProjectProblem(409, "Dataset inputs changed. Reload the video before publishing.")

    entry = _save_entry(row["project_id"], video_id, name, snapshot, frame_count, verify_inputs)
    logger.info("Dataset published project_id=%s video_id=%s dataset_id=%s revision=%s frame_count=%s",
                row["project_id"], video_id, dataset_id, revision, frame_count)
    return entry


def _owned_dataset(db: psycopg.Connection[DictRow], project_id: str, dataset_id: str) -> DictRow:
    row = db.execute(
        "SELECT id, name, video_id, snapshot, created_at, frame_count FROM datasets WHERE project_id=%s AND id=%s",
        (project_id, dataset_id),
    ).fetchone()
    if row is None:
        raise ProjectProblem(404, "Dataset does not exist in this project.")
    return row


@contextmanager
def _dataset_json_reader() -> Iterator[datasets.JsonReader]:
    connection = artifact_store.connection_string()
    if not connection:
        raise azure_storage.StorageError("Dataset storage is not configured.")
    with ExitStack() as resources:
        try:
            container = resources.enter_context(artifact_store.artifact_container(connection=connection))
        except (OSError, ValueError):
            raise azure_storage.StorageError("Could not open dataset storage.") from None

        def read_json(key: datasets.Artifact) -> dict:
            try:
                data = artifact_store.read_bytes(str(key), container=container)
            except FileNotFoundError:
                raise
            except (OSError, ValueError):
                raise azure_storage.StorageError("Could not read dataset storage.") from None
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError("Invalid dataset metadata.")
            return result

        yield read_json


@lru_cache(maxsize=48)
def _preview(snapshot_key: str, limit: int, _storage_scope: bytes) -> tuple:
    with _dataset_json_reader() as read_json:
        snapshot = read_json(snapshot_key)
        dataset_ids = snapshot["dataset_ids"] if snapshot.get("format") == "merged-v1" else None
        sources = datasets.load_dataset_sources(
            [snapshot_key], read_json=lambda key: snapshot if key == snapshot_key else read_json(key),
        )
        records, names = datasets.dataset_records(sources.values(), read_json=read_json)
    classes = sorted({cls for frame in records.values() for cls, boxes in frame.classes.items() if boxes},
                     key=lambda cls: (names[cls].casefold(), cls))
    keys = sorted(records)
    if len(keys) > limit:
        indices = ([len(keys) // 2] if limit == 1 else
                   [round(i * (len(keys) - 1) / (limit - 1)) for i in range(limit)])
        keys = [keys[index] for index in indices]
    samples = [
        (records[key].media, key[1], [names[cls] for cls in classes if records[key].classes.get(cls)])
        for key in keys
    ]
    return dataset_ids, [{"id": cls, "name": names[cls]} for cls in classes], samples


def detail(project_id: str, dataset_id: str, limit: int) -> dict:
    with database() as db:
        row = _owned_dataset(db, project_id, dataset_id)
        videos = db.execute(
            "SELECT id, media_key FROM videos WHERE project_id=%s AND media_key IS NOT NULL",
            (project_id,),
        ).fetchall()
    snapshot_key = row.pop("snapshot")
    # Scope the compact preview cache to the configured storage without retaining credentials in it.
    connection = artifact_store.connection_string() or ""
    container = os.environ.get("STUDIO_AZURE_CONTAINER") or "anemo"
    storage_scope = hashlib.sha256(f"{connection}\0{container}".encode()).digest()
    try:
        dataset_ids, classes, selected = _preview(snapshot_key, limit, storage_scope)
        if row["video_id"] is None and not (
            isinstance(dataset_ids, list) and all(isinstance(item, str) for item in dataset_ids)
        ):
            raise TypeError("Invalid merge metadata.")
    except (ValueError, FileNotFoundError) as error:
        raise ProjectProblem(422, f"Could not read this dataset's published labels. {error}") from None
    except (KeyError, TypeError):
        raise ProjectProblem(422, "Could not read this dataset's published labels. Invalid metadata.") from None
    by_media = {video["media_key"]: video["id"] for video in videos}
    samples = []
    for media, index, present in selected:
        if video_id := by_media.get(media):
            prefix = f"/api/projects/{quote(project_id, safe='')}/videos/{quote(video_id, safe='')}"
            samples.append({"video_id": video_id, "frame": index, "classes": present,
                            "url": f"{prefix}/frames/{index}/thumbnail"})
    if row["video_id"] is None:
        row["dataset_ids"] = dataset_ids
    return {**row, "classes": classes, "samples": samples}


def thumbnail_key(project_id: str, video_id: str, index: int) -> str:
    with database() as db:
        video = db.execute(
            "SELECT media_key, frame_count FROM videos WHERE project_id=%s AND id=%s", (project_id, video_id),
        ).fetchone()
    if video is None or index < 0 or not video["media_key"]:
        raise ProjectProblem(404, "Frame is unavailable.")
    if video["frame_count"] is not None and index >= video["frame_count"]:
        raise ProjectProblem(404, "Frame is unavailable.")
    return f"{video['media_key']}/frames/{index:06d}.jpg"


def rename(project_id: str, dataset_id: str, name: str) -> dict:
    with database(write=True) as db:
        updated = db.execute("UPDATE datasets SET name=%s WHERE project_id=%s AND id=%s", (name, project_id, dataset_id))
        if not updated.rowcount:
            raise ProjectProblem(404, "Dataset does not exist in this project.")
    logger.info("Dataset renamed project_id=%s dataset_id=%s", project_id, dataset_id)
    return {"id": dataset_id, "name": name}


def delete(project_id: str, dataset_id: str) -> dict:
    with database(write=True) as db:
        _owned_dataset(db, project_id, dataset_id)
        db.execute(
            """UPDATE fish_builds SET dataset_id=NULL, revision=revision+1,
                    message='The published dataset was deleted.' WHERE project_id=%s AND dataset_id=%s""",
            (project_id, dataset_id),
        )
        db.execute("DELETE FROM datasets WHERE project_id=%s AND id=%s", (project_id, dataset_id))
    # Existing merges, queued training, and trained model lineage can reference this immutable snapshot.
    logger.info("Dataset removed from catalog project_id=%s dataset_id=%s", project_id, dataset_id)
    return {"id": dataset_id}


def _merge_keys(db: psycopg.Connection[DictRow], project_id: str, dataset_ids: list[str]) -> list[str]:
    versions = db.execute(
        "SELECT id, snapshot FROM datasets WHERE project_id=%s AND id=ANY(%s)", (project_id, dataset_ids),
    ).fetchall()
    if len(versions) != len(dataset_ids):
        raise ProjectProblem(404, "One or more datasets do not exist in this project.")
    by_id = {row["id"]: row["snapshot"] for row in versions}
    return [by_id[dataset_id] for dataset_id in dataset_ids]


def merge(project_id: str, name: str, dataset_ids: list[str]) -> dict:
    ids = list(dict.fromkeys(dataset_ids))
    if len(ids) < 2:
        raise ProjectProblem(422, "Choose at least two distinct published datasets.")
    with database() as db:
        keys = _merge_keys(db, project_id, ids)
    try:
        with _dataset_json_reader() as read_json:
            sources = datasets.load_dataset_sources(keys, read_json=read_json)
            frame_count = datasets.validate_dataset(sources.values(), read_json=read_json)
    except (ValueError, FileNotFoundError) as error:
        raise ProjectProblem(422, f"Could not merge these datasets. {error}") from None
    except (KeyError, TypeError):
        raise ProjectProblem(422, "Could not merge these datasets. Invalid metadata.") from None

    def verify_inputs(db: psycopg.Connection[DictRow]) -> None:
        if _merge_keys(db, project_id, ids) != keys:
            raise ProjectProblem(409, "Dataset inputs changed. Reload the project before merging.")

    snapshot = {"format": "merged-v1", "id": uuid4().hex, "dataset_ids": ids, "sources": list(sources)}
    entry = _save_entry(project_id, None, name, snapshot, frame_count, verify_inputs)
    logger.info("Datasets merged project_id=%s dataset_id=%s source_count=%s frame_count=%s",
                project_id, entry["id"], len(ids), frame_count)
    return {**entry, "dataset_ids": ids}
