import logging
from pathlib import PurePosixPath
from typing import Annotated
from uuid import uuid4

import psycopg
from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

import project_repository
import source_storage

router = APIRouter()
logger = logging.getLogger(__name__)


class Video(BaseModel):
    id: str
    project_id: str | None = None
    name: str | None = None
    status: str | None = None
    width: int | None = None
    height: int | None = None
    frame_count: int | None = None
    duration: float | None = None
    created_at: str | None = None
    job_id: str | None = None
    error: str | None = None


@router.get("/api/projects/{project_id}/videos")
def list_videos(project_id: str) -> list[Video]:
    try:
        records = project_repository.list_videos(project_id)
    except psycopg.Error:
        logger.warning("Video list failed project_id=%s", project_id)
        raise HTTPException(503, "Could not read project videos.") from None
    if records is None:
        raise HTTPException(404, "Project does not exist.")
    return [Video(**record) for record in records]


def _discard_unreferenced_source(project_id: str, video_id: str, source_key: str) -> None:
    try:
        referenced = project_repository.source_is_referenced(source_key)
    except psycopg.Error:
        logger.warning("Video upload retained after inconclusive database check project_id=%s video_id=%s", project_id, video_id)
        return
    if not referenced:
        try:
            source_storage.delete_source(source_key)
        except source_storage.SourceStorageError:
            logger.warning("Video upload cleanup failed project_id=%s video_id=%s", project_id, video_id)


@router.post("/api/projects/{project_id}/videos", status_code=201)
def upload_video(project_id: str, file: Annotated[UploadFile, File()]) -> Video:
    try:
        exists = project_repository.project_exists(project_id)
    except psycopg.Error:
        logger.warning("Video upload project lookup failed project_id=%s", project_id)
        raise HTTPException(503, "Could not read the project.") from None
    if not exists:
        raise HTTPException(404, "Project does not exist.")

    video_id = uuid4().hex
    source_key = f"uploads/{video_id}/source"
    filename = (file.filename or "").replace("\\", "/").replace("\0", "")
    name = PurePosixPath(filename).name or "Video"
    try:
        source_hash = source_storage.write_source(source_key, file.file)
    except source_storage.EmptyUploadError as error:
        raise HTTPException(422, str(error)) from None
    except source_storage.SourceStorageError as error:
        logger.warning("Video upload storage failed project_id=%s video_id=%s", project_id, video_id)
        raise HTTPException(503, str(error)) from None

    try:
        record = project_repository.create_video_import(project_id, video_id, name, source_key, source_hash)
    except psycopg.Error:
        logger.warning("Video import transaction failed project_id=%s video_id=%s", project_id, video_id)
        _discard_unreferenced_source(project_id, video_id, source_key)
        raise HTTPException(503, "Could not queue the video import.") from None
    logger.info("Video import queued project_id=%s video_id=%s job_id=%s", project_id, video_id, record["job_id"])
    return Video(**record)
