"""Publish and manage private dataset versions."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from io import BytesIO
from typing import Annotated

import psycopg
from fastapi import APIRouter, HTTPException, Query, Response
from PIL import Image
from pydantic import BaseModel, Field, StringConstraints

import azure_storage
import dataset_repository

router = APIRouter()
logger = logging.getLogger(__name__)
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]


class PublishDataset(BaseModel):
    name: Name
    revision: int


class RenameDataset(BaseModel):
    name: Name


class MergeDatasets(BaseModel):
    name: Name
    dataset_ids: list[str] = Field(min_length=2)


@contextmanager
def _catalog_errors(action: str, item_id: str) -> Iterator[None]:
    try:
        yield
    except (psycopg.Error, azure_storage.StorageError) as error:
        logger.warning("Dataset operation unavailable action=%s item_id=%r error_type=%s",
                       action, item_id, type(error).__name__)
        raise HTTPException(503, "Could not complete the dataset request.") from None


@router.post("/api/videos/{video_id}/datasets", status_code=201)
def publish_dataset(video_id: str, body: PublishDataset) -> dict:
    try:
        return dataset_repository.publish(video_id, body.name, body.revision)
    except psycopg.Error as error:
        logger.warning("Dataset publication failed video_id=%r sqlstate=%s", video_id, error.sqlstate)
        raise HTTPException(503, "Could not publish the dataset.") from None


@router.get("/api/projects/{project_id}/datasets/{dataset_id}")
def get_dataset(project_id: str, dataset_id: str, limit: Annotated[int, Query(ge=1, le=24)] = 6) -> dict:
    with _catalog_errors("read", dataset_id):
        return dataset_repository.detail(project_id, dataset_id, limit)


@router.get(
    "/api/projects/{project_id}/videos/{video_id}/frames/{index}/thumbnail",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}}}},
)
def get_thumbnail(project_id: str, video_id: str, index: int) -> Response:
    with _catalog_errors("thumbnail", video_id):
        key = dataset_repository.thumbnail_key(project_id, video_id, index)
        try:
            contents = azure_storage.read_blob(key)
        except FileNotFoundError:
            raise HTTPException(404, "Frame is unavailable.") from None
        try:
            with Image.open(BytesIO(contents)) as frame, BytesIO() as thumbnail:
                if frame.width > 360 or frame.height > 240:
                    frame.draft("RGB", (360, 240))
                    frame.thumbnail((360, 240))
                    frame.save(thumbnail, "JPEG", quality=82)
                    contents = thumbnail.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise azure_storage.StorageError("Could not render the dataset thumbnail.") from None
    return Response(contents, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.patch("/api/projects/{project_id}/datasets/{dataset_id}")
def rename_dataset(project_id: str, dataset_id: str, body: RenameDataset) -> dict:
    with _catalog_errors("rename", dataset_id):
        return dataset_repository.rename(project_id, dataset_id, body.name)


@router.delete("/api/projects/{project_id}/datasets/{dataset_id}")
def delete_dataset(project_id: str, dataset_id: str) -> dict:
    with _catalog_errors("delete", dataset_id):
        return dataset_repository.delete(project_id, dataset_id)


@router.post("/api/projects/{project_id}/datasets/merge", status_code=201)
def merge_datasets(project_id: str, body: MergeDatasets) -> dict:
    with _catalog_errors("merge", project_id):
        return dataset_repository.merge(project_id, body.name, body.dataset_ids)
