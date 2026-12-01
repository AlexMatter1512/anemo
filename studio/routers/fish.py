"""Create fish datasets and inspect their saved analysis timeline."""

from typing import Annotated, Literal

from anemo_domain import fish_builder as builder, fish_steps, store
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, StringConstraints

import fish_timeline

router = APIRouter()
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]


class CreateBuild(BaseModel):
    name: Name
    workflow: Literal["automatic", "guided"] = "automatic"
    crop_review: Literal["auto", "review"] = "auto"
    species_review: Literal["auto", "auto_confident", "uncertain", "review"] = "uncertain"
    interval_scope: Literal["full", "top", "all"] = "top"
    detector_confidence: float = Field(default=0.2, gt=0, le=1, allow_inf_nan=False)
    sample_fps: float | None = Field(default=None, gt=0, le=60, allow_inf_nan=False)
    species_candidates: list[Name] | None = Field(default=None, min_length=1, max_length=1000)


class MotionStep(BaseModel):
    revision: int = Field(ge=0)
    skip: bool = False


class DetectorStep(BaseModel):
    revision: int = Field(ge=0)
    model_id: Name = store.MEGAFISH_ID
    scope: Literal["ranked", "range", "full"]
    rank: int | None = Field(default=None, ge=1, strict=True)
    start_frame: int | None = Field(default=None, ge=0, strict=True)
    end_frame: int | None = Field(default=None, ge=0, strict=True)
    detector_confidence: float = Field(default=0.2, gt=0, le=1, allow_inf_nan=False)
    sample_fps: float | None = Field(default=None, gt=0, le=60, allow_inf_nan=False)


@router.post("/api/videos/{video_id}/fish-builds", status_code=201)
def create_build(video_id: str, body: CreateBuild, request: Request) -> dict:
    with store.database(write=True) as db:
        build = builder.start(
            db, video_id, body.name, body.model_dump(exclude={"name"}), user_id=request.state.user.id,
        )
    return builder.detail(build)


@router.get("/api/fish-builds/{build_id}")
def get_build(build_id: str) -> dict:
    with store.database() as db:
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.post("/api/fish-builds/{build_id}/motion")
def motion_step(build_id: str, body: MotionStep, request: Request) -> dict:
    with store.database(write=True) as db:
        fish_steps.motion(db, build_id, user_id=request.state.user.id, **body.model_dump())
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.post("/api/fish-builds/{build_id}/detect")
def detect_step(build_id: str, body: DetectorStep, request: Request) -> dict:
    with store.database(write=True) as db:
        fish_steps.search(db, build_id, user_id=request.state.user.id, **body.model_dump(exclude_unset=True))
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.get("/api/fish-builds/{build_id}/timeline")
def get_timeline(build_id: str, response: Response) -> dict:
    with store.database() as db:
        build = store.one(db, "fish_builds", build_id)
        video = store.one(db, "videos", build["video_id"])
        job = store.one(db, "jobs", build["job_id"]) if build["job_id"] else None
    response.headers["Cache-Control"] = "private, no-store"
    return fish_timeline.load(build, video, job)


@router.get("/api/fish-builds/{build_id}/timeline/frames/{index}")
def inspected_frame(build_id: str, index: int, response: Response) -> dict:
    with store.database() as db:
        build = store.one(db, "fish_builds", build_id)
        video = store.one(db, "videos", build["video_id"])
    response.headers["Cache-Control"] = "private, no-store"
    return fish_timeline.exact_frame(build, video, index)
