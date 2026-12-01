"""Submit crop choices, species reviews, and fish dataset publication."""

from typing import Literal

from anemo_domain import fish_builder as builder, fish_identification as identification, store
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, model_validator

import agent_configuration

from .fish import Name

router = APIRouter()
ReviewPolicy = Literal["auto", "auto_confident", "uncertain", "review"]


class ModelChoice(BaseModel):
    model_id: str = Field(default=identification.MODEL_ID, pattern=f"^{agent_configuration.MODEL_ID.pattern}$")
    provider: Literal["openai", "gemini"] | None = None

    @model_validator(mode="after")
    def check_model(self):
        if self.provider is None and self.model_id != identification.MODEL_ID:
            raise ValueError("Choose BioCLIP 2 or an enabled provider model.")
        return self

    def check_access(self, db, user_id: str):
        if self.provider is not None:
            agent_configuration.model_credentials(db, user_id, self.provider, self.model_id)


class CropReview(ModelChoice):
    revision: int = Field(ge=0)
    selections: dict[str, list[str]] = Field(default_factory=dict)
    discarded: list[str] = Field(default_factory=list)
    identify: bool = True
    species_review: ReviewPolicy | None = None
    species_candidates: list[Name] | None = Field(default=None, min_length=1, max_length=1000)


class SpeciesDecision(BaseModel):
    decision: Literal["accepted", "unknown", "discarded"]
    species: Name | None = None

    @model_validator(mode="after")
    def check_species(self):
        if (self.species is not None) != (self.decision == "accepted"):
            raise ValueError("Only an accepted fish track has a species name.")
        return self


class SpeciesReview(BaseModel):
    revision: int = Field(ge=0)
    decisions: dict[str, SpeciesDecision]


class IdentifyTracks(ModelChoice):
    revision: int = Field(ge=0)
    selections: dict[str, list[str]] = Field(min_length=1)
    species_candidates: list[Name] | None = Field(default=None, min_length=1, max_length=1000)


class PublishTracks(BaseModel):
    revision: int = Field(ge=0)
    species_review: ReviewPolicy = "review"


@router.post("/api/fish-builds/{build_id}/crops")
def select_crops(build_id: str, body: CropReview, request: Request) -> dict:
    settings = body.model_dump(include={"species_review", "species_candidates"}, exclude_unset=True)
    with store.database(write=True) as db:
        if body.identify:
            body.check_access(db, request.state.user.id)
        builder.review_crops(db, build_id, body.revision, body.selections, set(body.discarded),
                             user_id=request.state.user.id, identify=body.identify, settings=settings,
                             model_id=body.model_id, provider=body.provider)
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.post("/api/fish-builds/{build_id}/species")
def select_species(build_id: str, body: SpeciesReview) -> dict:
    decisions = {track_id: decision.model_dump(exclude_none=True) for track_id, decision in body.decisions.items()}
    with store.database(write=True) as db:
        builder.review_species(db, build_id, body.revision, decisions)
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.post("/api/fish-builds/{build_id}/identify")
def identify_tracks(build_id: str, body: IdentifyTracks, request: Request) -> dict:
    with store.database(write=True) as db:
        body.check_access(db, request.state.user.id)
        identification.start(db, build_id, user_id=request.state.user.id, **body.model_dump(exclude_unset=True))
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)


@router.post("/api/fish-builds/{build_id}/publish")
def publish_tracks(build_id: str, body: PublishTracks) -> dict:
    with store.database(write=True) as db:
        identification.publish(db, build_id, body.revision, body.species_review)
        build = store.one(db, "fish_builds", build_id)
    return builder.detail(build)
