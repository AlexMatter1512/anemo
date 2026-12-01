import logging
from collections.abc import Callable

import psycopg
from fastapi import APIRouter, HTTPException, Request
from psycopg.rows import DictRow

import job_repository
import project_repository
from worker_inventory import UNKNOWN_WORKERS, WorkerSnapshot


router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/api/workers")
async def get_workers(request: Request) -> WorkerSnapshot:
    return getattr(request.app.state, "worker_inventory", UNKNOWN_WORKERS)


def _job_response(job_id: str, action: str, operation: Callable[[str], DictRow | None]) -> dict:
    try:
        row = operation(job_id)
    except job_repository.JobConflict as error:
        raise HTTPException(409, str(error)) from None
    except psycopg.Error as error:
        logger.warning("Job request failed action=%s job_id=%r sqlstate=%s", action, job_id, error.sqlstate)
        raise HTTPException(503, f"Could not {action} the job.") from None
    if row is None:
        raise HTTPException(404, "Job does not exist.")
    return project_repository.public_job(row)


@router.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    return _job_response(job_id, "read", job_repository.get_job)


@router.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    return _job_response(job_id, "cancel", job_repository.cancel_job)


@router.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str, request: Request) -> dict:
    return _job_response(job_id, "retry", lambda id: job_repository.retry_job(id, user_id=request.state.user.id))
