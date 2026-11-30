"""Save structural and manual label decisions during fish review."""

import json
from typing import Annotated, Literal

from anemo_domain import fish_builder as builder, store
from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator

from .fish import Name

router = APIRouter()


class TrackDecision(BaseModel):
    revision: int = Field(ge=0)
    action: Literal["manual", "approve", "discard", "restore"]
    species: Name | None = None
    kept_frames: list[Annotated[int, Field(ge=0, strict=True)]] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_fields(self):
        if self.action in ("manual", "approve"):
            if self.species is None:
                raise ValueError("Enter a class name.")
            if self.action == "approve" and self.kept_frames is not None:
                raise ValueError("Edit retained frames in track review.")
        elif self.species is not None or self.kept_frames is not None:
            raise ValueError("Only manual classification accepts a name and kept frames.")
        return self


class ObservationSelection(BaseModel, extra="forbid"):
    revision: int = Field(ge=0)
    track_id: str
    observation_id: str | None = None
    observation_ids: list[str] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_selection(self):
        if (self.observation_id is None) == (self.observation_ids is None):
            raise ValueError("Choose the observations to edit.")
        if self.observation_ids and len(set(self.observation_ids)) != len(self.observation_ids):
            raise ValueError("Choose each observation once.")
        return self


class FrameEdit(ObservationSelection):
    action: Literal["drop", "restore_frame"]


class MoveFrames(ObservationSelection):
    action: Literal["move"]
    target_track_id: str | None


class MergeTracks(BaseModel, extra="forbid"):
    revision: int = Field(ge=0)
    action: Literal["merge"]
    track_ids: list[str] = Field(min_length=2)
    species: Name | None = None


class DiscardTracks(BaseModel, extra="forbid"):
    revision: int = Field(ge=0)
    action: Literal["discard"]
    track_ids: list[str] = Field(min_length=1)


class ReviewRevision(BaseModel):
    revision: int = Field(ge=0)


@router.post("/api/fish-builds/{build_id}/track-edits")
def edit_tracks(build_id: str, body: Annotated[FrameEdit | MoveFrames | MergeTracks | DiscardTracks, Field(discriminator="action")]):
    with store.database(write=True) as db:
        builder.edit_tracks(db, build_id, **body.model_dump())
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.post("/api/fish-builds/{build_id}/tracks/{track_id}/decision")
def save_track_decision(build_id: str, track_id: str, body: TrackDecision):
    with store.database(write=True) as db:
        builder.save_track_decision(db, build_id, track_id, **body.model_dump())
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.post("/api/fish-builds/{build_id}/reopen-crops")
def reopen_crops(build_id: str, body: ReviewRevision):
    with store.database(write=True) as db:
        builder.reopen_crops(db, build_id, body.revision)
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.delete("/api/projects/{project_id}/fish-builds/{build_id}")
def delete_build(project_id: str, build_id: str):
    with store.database(write=True) as db:
        build = store.one(db, "fish_builds", build_id)
        if build["project_id"] != project_id:
            raise store.Problem(404, "This build does not belong to the project.")
        kinds = [*builder.JOB_STAGES, "fish_sam", "fish_identify_track"]
        jobs = db.execute(
            """SELECT id,generation,status FROM jobs WHERE project_id=%s AND kind=ANY(%s)
               AND params::jsonb->>'build_id'=%s""",
            (project_id, kinds, build_id),
        ).fetchall()
        cancellations = [store.workflow_id(job) for job in jobs if job["status"] in ("queued", "running", "cancelled")]
        if cancellations:
            db.execute(
                "INSERT INTO cancellations(workflow_id) SELECT unnest(%s::text[]) ON CONFLICT DO NOTHING",
                (cancellations,),
            )
        db.execute("DELETE FROM fish_track_identifications WHERE build_id=%s", (build_id,))
        db.execute("DELETE FROM fish_builds WHERE id=%s", (build_id,))
        db.execute("DELETE FROM jobs WHERE id=ANY(%s)", ([job["id"] for job in jobs],))
    return {"id": build_id}
