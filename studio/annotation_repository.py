"""Persist project classes and versioned video annotations in Studio."""

import json
import logging
from typing import Annotated
from uuid import uuid4

from psycopg.errors import UniqueViolation
from psycopg.rows import DictRow
from pydantic import BaseModel, Field, StringConstraints, model_validator

import azure_storage
from project_repository import ProjectProblem, database

logger = logging.getLogger(__name__)

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Instance(BaseModel):
    id: Identifier
    class_id: Identifier


class Prompt(BaseModel):
    object_id: Identifier
    frame: int = Field(ge=0)
    x: Unit
    y: Unit
    positive: bool


class Review(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    class_ids: list[Identifier] = Field(min_length=1)

    @model_validator(mode="after")
    def ordered(self):
        if self.end < self.start:
            raise ValueError("Review end precedes start")
        return self


class Annotation(BaseModel):
    revision: int = Field(ge=0)
    objects: list[Instance]
    prompts: list[Prompt]
    reviews: list[Review]


def initialize_annotations() -> None:
    with database(write=True) as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS classes (
                id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects, name TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS classes_by_project_name ON classes
                (project_id, (translate(name, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')) COLLATE "C");
            """
        )


def create_class(project_id: str, name: str) -> dict[str, str]:
    class_id = uuid4().hex
    try:
        with database(write=True) as db:
            if db.execute("SELECT 1 FROM projects WHERE id=%s", (project_id,)).fetchone() is None:
                raise ProjectProblem(404, "Project does not exist")
            db.execute("INSERT INTO classes (id, project_id, name) VALUES (%s, %s, %s)", (class_id, project_id, name))
    except UniqueViolation as error:
        if error.diag.constraint_name == "classes_by_project_name":
            raise ProjectProblem(409, "A record with that name already exists.") from None
        raise
    logger.info("Project class created project_id=%s class_id=%s", project_id, class_id)
    return {"id": class_id, "name": name}


def get_annotation(video_id: str) -> DictRow:
    with database() as db:
        row = db.execute("SELECT * FROM annotations WHERE video_id=%s", (video_id,)).fetchone()
    if row is None:
        raise ProjectProblem(404, "Video does not exist")
    return row


def _validate_document(body: Annotation, classes: set[str], frame_count: int) -> None:
    ids = {obj.id for obj in body.objects}
    if len(ids) != len(body.objects) or any(obj.class_id not in classes for obj in body.objects):
        raise ProjectProblem(422, "Use a distinct instance ID and a project class for every object")
    if any(prompt.object_id not in ids or prompt.frame >= frame_count for prompt in body.prompts):
        raise ProjectProblem(422, "A prompt refers to an unknown object or frame")
    if any(review.end >= frame_count or not set(review.class_ids) <= classes for review in body.reviews):
        raise ProjectProblem(422, "Review ranges must use valid frames and project classes")


def save_annotation(video_id: str, body: Annotation) -> DictRow:
    with database(write=True) as db:
        row = db.execute(
            """
            SELECT annotations.*, videos.status, videos.project_id, videos.frame_count
            FROM videos LEFT JOIN annotations ON annotations.video_id=videos.id
            WHERE videos.id=%s
            """,
            (video_id,),
        ).fetchone()
        if row is None:
            raise ProjectProblem(404, "Video does not exist")
        if row["status"] != "ready":
            raise ProjectProblem(409, "Video preparation must finish first")
        if row["video_id"] is None:
            raise ProjectProblem(404, "Video does not exist")
        if row["revision"] != body.revision:
            raise ProjectProblem(409, "Annotations changed. Reload this video before saving.")

        classes = {
            record["id"] for record in
            db.execute("SELECT id FROM classes WHERE project_id=%s", (row["project_id"],))
        }
        _validate_document(body, classes, row["frame_count"] or 0)
        document = body.model_dump(exclude={"revision"})
        old = json.loads(row["document"])
        if document == old:
            return row

        labels_changed = document["objects"] != old.get("objects", []) or document["prompts"] != old.get("prompts", [])
        if labels_changed:
            document["reviews"] = []
        revision = row["revision"] + 1
        tracked = revision if not labels_changed and row["tracked_revision"] == row["revision"] else None
        saved = db.execute(
            """
            UPDATE annotations SET revision=%s, document=%s, masks_key=%s, tracked_revision=%s, active_track=NULL
            WHERE video_id=%s RETURNING *
            """,
            (revision, json.dumps(document), None if labels_changed else row["masks_key"], tracked, video_id),
        ).fetchone()
    logger.info("Annotation saved video_id=%s revision=%s", video_id, revision)
    return saved


def _read_masks(key: str) -> dict:
    try:
        masks = json.loads(azure_storage.read_blob(key))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise azure_storage.StorageError("Invalid annotation masks in storage.") from None
    if not isinstance(masks, dict):
        raise azure_storage.StorageError("Invalid annotation masks in storage.")
    return masks


def frame_masks(row: DictRow, index: int) -> dict:
    key = row["masks_key"]
    if not key:
        return {}
    prefix, _, _ = key.rpartition("/")
    frame_key = f"{prefix}/masks/{index}.json" if prefix else f"masks/{index}.json"
    try:
        return _read_masks(frame_key)
    except FileNotFoundError:
        return _read_masks(key).get(str(index), {})


def annotation_view(row: DictRow, frame: int | None = None) -> dict:
    if frame is not None:
        masks = {str(frame): frame_masks(row, frame)}
    else:
        masks = _read_masks(row["masks_key"]) if row["masks_key"] else {}
    return {
        **json.loads(row["document"]),
        "revision": row["revision"],
        "tracked_revision": row["tracked_revision"],
        "masks": masks,
    }
