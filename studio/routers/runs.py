import logging
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints

import azure_storage
import project_repository

router = APIRouter()
logger = logging.getLogger(__name__)


class Inference(BaseModel):
    model_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    confidence: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] = 0.25
    class_scope: Literal["all", "dataset"] | None = None


@router.post("/api/videos/{video_id}/runs", status_code=202)
def create_run(video_id: str, body: Inference, request: Request) -> dict:
    try:
        job = project_repository.create_analysis(
            video_id, body.model_id, body.confidence, body.class_scope, user_id=request.state.user.id,
        )
    except psycopg.Error:
        logger.warning("Analysis could not be queued video_id=%r", video_id)
        raise HTTPException(503, "Could not queue the analysis.") from None
    logger.info("Analysis queued user_id=%s project_id=%s video_id=%s job_id=%s model_id=%s",
                job["user_id"], job["project_id"], job["video_id"], job["id"], job["model_id"])
    return project_repository.public_job(job, read_progress=False)


@router.get("/api/runs/{run_id}/results")
def get_results(run_id: str) -> Response:
    try:
        key = project_repository.analysis_results_key(run_id)
    except psycopg.Error:
        logger.warning("Analysis lookup failed job_id=%r", run_id)
        raise HTTPException(503, "Could not read the analysis run.") from None
    try:
        data = azure_storage.read_blob(key)
    except FileNotFoundError:
        raise HTTPException(404, "Analysis result does not exist.") from None
    except azure_storage.StorageError:
        logger.warning("Analysis download failed job_id=%r", run_id)
        raise HTTPException(503, "Could not read the analysis result from storage.") from None
    return Response(data, media_type="application/json", headers={"Cache-Control": "private, no-store"})
