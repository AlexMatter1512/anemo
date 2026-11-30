"""Publish reviewed annotation datasets."""

import logging
from typing import Annotated

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

import dataset_repository

router = APIRouter()
logger = logging.getLogger(__name__)


class PublishDataset(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]
    revision: int


@router.post("/api/videos/{video_id}/datasets", status_code=201)
def publish_dataset(video_id: str, body: PublishDataset) -> dict:
    try:
        return dataset_repository.publish(video_id, body.name, body.revision)
    except psycopg.Error as error:
        logger.warning("Dataset publication failed video_id=%r sqlstate=%s", video_id, error.sqlstate)
        raise HTTPException(503, "Could not publish the dataset.") from None
