import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, StringConstraints

import annotation_repository as annotations
import azure_storage
from project_repository import public_job

router = APIRouter()
logger = logging.getLogger(__name__)


class ClassCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]


@router.post("/api/projects/{project_id}/classes", status_code=201)
def create_class(project_id: str, body: ClassCreate) -> dict[str, str]:
    try:
        return annotations.create_class(project_id, body.name)
    except psycopg.Error as error:
        logger.warning("Project class could not be saved project_id=%r sqlstate=%s", project_id, error.sqlstate)
        raise HTTPException(503, "Could not save the project class.") from None


@contextmanager
def _annotation_response(response: Response, video_id: str, action: str) -> Iterator[None]:
    try:
        yield
    except psycopg.Error as error:
        logger.warning("Annotation request failed action=%s video_id=%r sqlstate=%s", action, video_id, error.sqlstate)
        raise HTTPException(503, f"Could not {action} the annotation.") from None
    except FileNotFoundError:
        raise HTTPException(404, "Annotation masks do not exist.") from None
    except azure_storage.StorageError:
        logger.warning("Annotation mask download failed video_id=%r", video_id)
        raise HTTPException(503, "Could not read the annotation masks from storage.") from None
    response.headers["Cache-Control"] = "private, no-store"


@router.get("/api/videos/{video_id}/annotation")
def get_annotation(video_id: str, response: Response, frame: int | None = None) -> dict:
    with _annotation_response(response, video_id, "read"):
        return annotations.annotation_view(annotations.get_annotation(video_id), frame)


@router.put("/api/videos/{video_id}/annotation")
def save_annotation(video_id: str, body: annotations.Annotation, response: Response, frame: int | None = None) -> dict:
    with _annotation_response(response, video_id, "save"):
        return annotations.annotation_view(annotations.save_annotation(video_id, body), frame)


@router.get("/api/videos/{video_id}/masks/{index}")
def get_masks(video_id: str, index: int, response: Response) -> dict:
    with _annotation_response(response, video_id, "read"):
        return annotations.frame_masks(annotations.get_annotation(video_id), index)


@router.post("/api/videos/{video_id}/track", status_code=202)
def create_track(video_id: str, body: annotations.TrackRequest, request: Request) -> dict:
    try:
        job = annotations.create_track(video_id, body, user_id=request.state.user.id)
    except psycopg.Error as error:
        logger.warning("Tracking could not be queued video_id=%r sqlstate=%s", video_id, error.sqlstate)
        raise HTTPException(503, "Could not queue tracking.") from None
    except azure_storage.StorageError:
        logger.warning("Tracking input could not be saved video_id=%r", video_id)
        raise HTTPException(503, "Could not save the tracking input to storage.") from None
    return public_job(job, read_progress=False)
