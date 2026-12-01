"""Queue detector training against immutable dataset versions."""

import logging
from typing import Annotated

import psycopg
from anemo_domain import store
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints


router = APIRouter()
logger = logging.getLogger(__name__)
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140, pattern=r"^[^\x00]+$")]
Identifier = Annotated[str, StringConstraints(min_length=1, max_length=120, pattern=r"^[^\x00]+$")]


class TrainingRequest(BaseModel):
    name: Name
    model_id: Identifier
    dataset_ids: list[Identifier] = Field(min_length=1)
    epochs: int = Field(default=20, ge=1, le=1000)


@router.post("/api/projects/{project_id}/train", status_code=202)
def train(project_id: str, body: TrainingRequest, request: Request) -> dict:
    dataset_ids = list(dict.fromkeys(body.dataset_ids))
    try:
        with store.database(write=True) as db:
            store.one(db, "projects", project_id)
            checkpoint = store.checkpoint(db, project_id, body.model_id)
            datasets = [store.one(db, "datasets", dataset_id) for dataset_id in dataset_ids]
            if any(dataset["project_id"] != project_id for dataset in datasets):
                raise store.Problem(404, "Dataset is outside this project")
            job = store.add_job(
                db,
                project_id,
                "train",
                {
                    "name": body.name,
                    "checkpoint": checkpoint,
                    "epochs": body.epochs,
                    "dataset_ids": dataset_ids,
                    "snapshots": [dataset["snapshot"] for dataset in datasets],
                },
                model=body.model_id,
                user_id=request.state.user.id,
            )
    except psycopg.Error as error:
        logger.warning("Training request failed project_id=%r sqlstate=%s", project_id, error.sqlstate)
        raise HTTPException(503, "Could not queue detector training.") from None

    logger.info("Training queued user_id=%s project_id=%s job_id=%s model_id=%s dataset_count=%d",
                job["user_id"], project_id, job["id"], body.model_id, len(dataset_ids))
    return store.job_view(job, read_progress=False)
