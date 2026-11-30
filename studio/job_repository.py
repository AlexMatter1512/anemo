"""Read and transition job state in the Studio metadata store."""

import logging

from psycopg.rows import DictRow

from project_repository import database


logger = logging.getLogger(__name__)
# Other job kinds need their annotation or build state handled alongside the job.
SUPPORTED_JOB_KINDS = {"import", "analysis"}


class JobConflict(Exception):
    pass


def get_job(job_id: str) -> DictRow | None:
    with database() as db:
        return db.execute("SELECT * FROM jobs WHERE id=%s", (job_id,)).fetchone()


def cancel_job(job_id: str) -> DictRow | None:
    with database(write=True) as db:
        job = db.execute("SELECT * FROM jobs WHERE id=%s FOR UPDATE", (job_id,)).fetchone()
        if job is None or job["status"] not in {"queued", "running"}:
            return job
        if job["kind"] not in SUPPORTED_JOB_KINDS:
            raise JobConflict("Cancellation is not available for this job type.")

        workflow_id = f"studio-{job_id}-{job['generation']}"
        cancelled = db.execute(
            "UPDATE jobs SET status='cancelled',dispatched=0 WHERE id=%s RETURNING *", (job_id,),
        ).fetchone()
        db.execute(
            "INSERT INTO cancellations(workflow_id) VALUES (%s) ON CONFLICT (workflow_id) DO NOTHING",
            (workflow_id,),
        )
        if job["kind"] == "import":
            db.execute("UPDATE videos SET status='failed' WHERE id=%s", (job["video_id"],))

    logger.info("Job cancellation queued job_id=%s generation=%s kind=%s", job_id, job["generation"], job["kind"])
    return cancelled


def retry_job(job_id: str) -> DictRow | None:
    with database(write=True) as db:
        job = db.execute("SELECT * FROM jobs WHERE id=%s FOR UPDATE", (job_id,)).fetchone()
        if job is None:
            return None
        if job["status"] not in {"failed", "cancelled"}:
            raise JobConflict("Only failed or cancelled jobs can be retried.")
        if job["kind"] not in SUPPORTED_JOB_KINDS:
            raise JobConflict("Retry is not available for this job type.")

        queued = db.execute(
            """
            UPDATE jobs SET status='queued',generation=generation+1,dispatched=0,error=NULL,result_key=NULL
            WHERE id=%s RETURNING *
            """,
            (job_id,),
        ).fetchone()
        if job["kind"] == "import":
            db.execute("UPDATE videos SET status='processing' WHERE id=%s", (job["video_id"],))

    logger.info("Job retry queued job_id=%s generation=%s kind=%s", job_id, queued["generation"], job["kind"])
    return queued
