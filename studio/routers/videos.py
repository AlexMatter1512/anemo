import logging
import re
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import PurePosixPath
from typing import Annotated
from uuid import uuid4

import psycopg
from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from psycopg.rows import DictRow
from pydantic import BaseModel, StringConstraints

import azure_storage
import project_repository
import source_storage
import video_motion

router = APIRouter()
logger = logging.getLogger(__name__)
PRIVATE_MEDIA_HEADERS = {"Cache-Control": "private, no-store"}
BYTE_RANGE = re.compile(r"bytes=([0-9]*)-([0-9]*)", re.IGNORECASE | re.ASCII)
PREVIEW_CONTENT = {"video/mp4": {"schema": {"type": "string", "format": "binary"}}}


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
    has_motion_analysis: bool = False
    has_detection: bool = False


class ProjectVideoSource(BaseModel):
    source_project_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    video_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]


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


@router.post("/api/videos/{video_id}/motion", status_code=202)
def queue_motion(video_id: str, request: Request) -> dict:
    job = video_motion.queue(video_id, user_id=request.state.user.id)
    logger.info("Video motion analysis requested user_id=%s project_id=%s video_id=%s job_id=%s status=%s",
                request.state.user.id, job["project_id"], video_id, job["id"], job["status"])
    return project_repository.public_job(job, read_progress=False)


@router.get("/api/videos/{video_id}/motion")
def get_motion(video_id: str) -> dict:
    return {"analysis": video_motion.timeline(video_id)}


@router.post("/api/projects/{project_id}/videos/from-project", status_code=201,
             responses={200: {"model": Video, "description": "The video is already in this project."}})
def add_project_video(project_id: str, body: ProjectVideoSource, response: Response) -> Video:
    try:
        record, created = project_repository.add_project_video(project_id, body.source_project_id, body.video_id)
    except psycopg.Error:
        logger.warning("Project video add failed project_id=%r source_video_id=%r", project_id, body.video_id)
        raise HTTPException(503, "Could not add the video to this project.") from None
    if created:
        logger.info("Project video added project_id=%s video_id=%s source_video_id=%s",
                    project_id, record["id"], body.video_id)
    else:
        response.status_code = 200
    return Video(**record)


def _ready_video(video_id: str) -> DictRow:
    try:
        video = project_repository.get_video_media(video_id)
    except psycopg.Error:
        logger.warning("Video media lookup failed video_id=%r", video_id)
        raise HTTPException(503, "Could not read video metadata.") from None
    if video is None:
        raise HTTPException(404, "Video does not exist.")
    if video["status"] != "ready" or not video["media_key"]:
        raise HTTPException(409, "Video preparation must finish first.")
    return video


@router.get(
    "/api/videos/{video_id}/frames/{index}",
    response_class=Response,
    responses={
        200: {
            "description": "Indexed JPEG frame",
            "content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
)
def get_frame(video_id: str, index: int) -> Response:
    video = _ready_video(video_id)
    frame_count = video["frame_count"]
    if index < 0 or (frame_count is not None and index >= frame_count):
        raise HTTPException(404, "Frame is outside this video.")

    key = f"{video['media_key']}/frames/{index:06d}.jpg"
    try:
        contents = azure_storage.read_blob(key)
    except FileNotFoundError:
        raise HTTPException(404, "Frame does not exist.") from None
    except azure_storage.StorageError:
        logger.warning("Frame download failed video_id=%r frame_index=%s", video_id, index)
        raise HTTPException(503, "Could not read the frame from storage.") from None
    return Response(contents, media_type="image/jpeg", headers=PRIVATE_MEDIA_HEADERS)


@router.get("/api/videos/{video_id}/manifest")
def get_manifest(video_id: str) -> Response:
    video = _ready_video(video_id)
    try:
        contents = azure_storage.read_blob(f"{video['media_key']}/manifest.json")
    except FileNotFoundError:
        raise HTTPException(404, "Frame timestamps do not exist.") from None
    except azure_storage.StorageError:
        logger.warning("Video manifest download failed video_id=%r", video_id)
        raise HTTPException(503, "Could not read frame timestamps from storage.") from None
    return Response(contents, media_type="application/json", headers=PRIVATE_MEDIA_HEADERS)


def _open_preview(video_id: str) -> Iterator[azure_storage.BlobDownload]:
    video = _ready_video(video_id)
    with ExitStack() as stack:
        try:
            blob = stack.enter_context(azure_storage.open_blob(f"{video['media_key']}/preview.mp4"))
        except FileNotFoundError:
            raise HTTPException(404, "Video preview does not exist.") from None
        except azure_storage.StorageError:
            logger.warning("Video preview lookup failed video_id=%r", video_id)
            raise HTTPException(503, "Could not read the preview from storage.") from None
        yield blob


def _bounded_offset(value: str, size: int) -> int:
    # Bound conversion even if the request contains more digits than Python allows.
    digits = value.lstrip("0") or "0"
    return size if len(digits) > len(str(size)) else min(int(digits), size)


def _preview_range(value: str, size: int) -> tuple[int, int] | None:
    match = BYTE_RANGE.fullmatch(value.strip())
    if not match:
        return None
    first, last = match.groups()
    if first:
        start = _bounded_offset(first, size)
        end = _bounded_offset(last, size - 1) if last and size else size - 1
        return start, end
    if last:
        return size - _bounded_offset(last, size), size - 1
    return None


def _preview_chunks(chunks: Iterator[bytes], video_id: str) -> Iterator[bytes]:
    try:
        yield from chunks
    except (FileNotFoundError, azure_storage.StorageError):
        logger.warning("Video preview stream interrupted video_id=%r", video_id)
        raise


@router.head("/api/videos/{video_id}/preview", response_class=Response)
@router.get(
    "/api/videos/{video_id}/preview",
    response_class=StreamingResponse,
    responses={
        200: {"description": "MP4 preview", "content": PREVIEW_CONTENT},
        206: {"description": "Partial MP4 preview", "content": PREVIEW_CONTENT},
        416: {"description": "Byte range does not overlap the preview"},
    },
)
def get_preview(
    video_id: str,
    request: Request,
    blob: Annotated[azure_storage.BlobDownload, Depends(_open_preview, scope="request")],
) -> Response:
    headers = {**PRIVATE_MEDIA_HEADERS, "Accept-Ranges": "bytes", "ETag": blob.etag}
    status = 200
    start, end = 0, blob.size - 1
    if request.method == "GET" and request.headers.get("if-range", blob.etag) == blob.etag:
        interval = _preview_range(",".join(request.headers.getlist("range")), blob.size)
        if interval is not None:
            start, end = interval
            if start > end:
                headers["Content-Range"] = f"bytes */{blob.size}"
                return Response(status_code=416, headers=headers)
            status = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{blob.size}"

    length = end - start + 1
    headers["Content-Length"] = str(length)
    if request.method == "HEAD" or length == 0:
        return Response(media_type="video/mp4", headers=headers)

    try:
        chunks = blob.download(offset=start, length=length)
    except FileNotFoundError:
        raise HTTPException(404, "Video preview does not exist.") from None
    except azure_storage.StorageError:
        logger.warning("Video preview download failed video_id=%r", video_id)
        raise HTTPException(503, "Could not read the preview from storage.") from None
    return StreamingResponse(
        _preview_chunks(chunks, video_id), status_code=status, headers=headers, media_type="video/mp4"
    )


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
def upload_video(project_id: str, file: Annotated[UploadFile, File()], request: Request) -> Video:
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
        record = project_repository.create_video_import(
            project_id, video_id, name, source_key, source_hash, user_id=request.state.user.id,
        )
    except psycopg.Error:
        logger.warning("Video import transaction failed project_id=%s video_id=%s", project_id, video_id)
        _discard_unreferenced_source(project_id, video_id, source_key)
        raise HTTPException(503, "Could not queue the video import.") from None
    logger.info("Video import queued user_id=%s project_id=%s video_id=%s job_id=%s",
                request.state.user.id, project_id, video_id, record["job_id"])
    return Video(**record)
