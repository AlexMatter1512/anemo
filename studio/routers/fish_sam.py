"""Prepare manual SAM fish tracks and inspect their indexed masks."""

from typing import Annotated, Literal

from anemo_domain import fish_builder, fish_sam, store
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field, StringConstraints

router = APIRouter()
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]


class SamPoint(BaseModel):
    frame: int = Field(ge=0, strict=True)
    x: float = Field(ge=0, le=1, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, allow_inf_nan=False)
    positive: bool


class SamTracking(BaseModel):
    revision: int = Field(ge=0)
    mode: Literal["preview", "propagate"]
    frame: int = Field(ge=0, strict=True)
    prompts: list[SamPoint] = Field(min_length=1)
    scope: Literal["full", "ranked", "range"] = "full"
    rank: int | None = Field(default=None, ge=1, strict=True)
    start_frame: int | None = Field(default=None, ge=0, strict=True)
    end_frame: int | None = Field(default=None, ge=0, strict=True)


class AddSamTrack(BaseModel):
    revision: int = Field(ge=0)
    species: Name | None = None


@router.post("/api/fish-builds/{build_id}/sam", status_code=202)
def start_sam(build_id: str, body: SamTracking, request: Request) -> dict:
    job = fish_sam.start(build_id, user_id=request.state.user.id, **body.model_dump())
    return store.job_view(job, read_progress=False)


@router.get("/api/fish-builds/{build_id}/sam/{job_id}/frames/{index}")
def sam_frame(build_id: str, job_id: str, index: int, response: Response) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    return fish_sam.frame_result(build_id, job_id, index)


@router.post("/api/fish-builds/{build_id}/sam/{job_id}/add")
def add_sam_track(build_id: str, job_id: str, body: AddSamTrack) -> dict:
    build = fish_sam.add(build_id, job_id, **body.model_dump())
    return fish_builder.detail(build)
