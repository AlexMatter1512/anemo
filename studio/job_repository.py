"""Read and transition job state in the Studio metadata store."""

import json
import logging

from anemo_domain import fish_builder, fish_identification
from psycopg.rows import DictRow

from project_repository import ProjectProblem, database


logger = logging.getLogger(__name__)
# Other job kinds need their build state handled alongside the job.
SUPPORTED_JOB_KINDS = {
    "import", "analysis", "track", "train", "video_motion", "fish_sam", "fish_identify_track",
    *fish_builder.JOB_STAGES,
}


class JobConflict(Exception):
    pass


def initialize_job_ownership() -> None:
    with database(write=True) as db:
        db.execute("""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conrelid = 'jobs'::regclass AND conname = 'jobs_user_id_fkey'
                ) THEN
                    ALTER TABLE jobs ADD CONSTRAINT jobs_user_id_fkey
                    FOREIGN KEY (user_id) REFERENCES studio_users(id);
                END IF;
            END;
            $$;
            """)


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
        elif job["kind"] in fish_builder.JOB_STAGES:
            fish_builder.job_status(db, job, "cancelled", "Build cancelled.")

    logger.info("Job cancellation queued job_id=%s generation=%s kind=%s", job_id, job["generation"], job["kind"])
    return cancelled


def retry_job(job_id: str, *, user_id: str | None = None) -> DictRow | None:
    with database(write=True) as db:
        job = db.execute("SELECT * FROM jobs WHERE id=%s FOR UPDATE", (job_id,)).fetchone()
        if job is None:
            return None
        if job["status"] not in {"failed", "cancelled"}:
            raise JobConflict("Only failed or cancelled jobs can be retried.")
        if job["kind"] not in SUPPORTED_JOB_KINDS:
            raise JobConflict("Retry is not available for this job type.")
        if job["kind"] in {"fish_identify", "fish_identify_track"}:
            settings = json.loads(job["params"]).get("settings", {})
            if settings.get("identification_provider") and job["user_id"] != user_id:
                raise ProjectProblem(403, "Only the user who requested provider identification can retry it.")
        if job["kind"] == "video_motion":
            params = json.loads(job["params"])
            current = db.execute(
                "SELECT 1 FROM videos WHERE id=%s AND status='ready' AND media_key=%s",
                (job["video_id"], params["media"]),
            ).fetchone()
            if current is None:
                raise JobConflict("The video changed. Run motion analysis on the current video.")
            active = db.execute(
                """SELECT 1 FROM jobs WHERE video_id=%s AND kind='video_motion'
                   AND status IN ('queued','running') LIMIT 1""",
                (job["video_id"],),
            ).fetchone()
            if active is not None:
                raise JobConflict("Motion analysis is already running for this video.")

        queued = db.execute(
            """
            UPDATE jobs SET status='queued',generation=generation+1,dispatched=0,error=NULL,result_key=NULL
            WHERE id=%s RETURNING *
            """,
            (job_id,),
        ).fetchone()
        if job["kind"] == "import":
            db.execute("UPDATE videos SET status='processing' WHERE id=%s", (job["video_id"],))
        elif job["kind"] == "track":
            params = json.loads(job["params"])
            updated = db.execute(
                """
                UPDATE annotations SET active_track=%s FROM videos
                WHERE annotations.video_id=videos.id AND videos.id=%s AND annotations.revision=%s
                    AND videos.status='ready' AND videos.media_key=%s
                """,
                (job_id, job["video_id"], params["revision"], params["media"]),
            )
            if not updated.rowcount:
                raise JobConflict("The video or its annotations changed. Start tracking the current revision.")
        elif job["kind"] in fish_builder.JOB_STAGES:
            stage = fish_builder.JOB_STAGES[job["kind"]]
            if not fish_builder.job_status(db, job, stage, "Retrying the build stage."):
                raise JobConflict("This build has advanced past the selected job.")
        elif job["kind"] == "fish_sam":
            params = json.loads(job["params"])
            current = db.execute(
                """SELECT 1 FROM fish_builds JOIN videos ON videos.id=fish_builds.video_id
                   WHERE fish_builds.id=%s AND fish_builds.revision=%s
                   AND fish_builds.status IN ('crop_review','empty') AND videos.media_key=%s""",
                (params["build_id"], params["revision"], params["media"]),
            ).fetchone()
            if current is None:
                raise JobConflict("The fish review changed. Track the current revision.")
        elif job["kind"] == "fish_identify_track" and not fish_identification.current_job(db, job):
            raise JobConflict("The track evidence changed. Identify the current crops.")

    logger.info("Job retry queued job_id=%s generation=%s kind=%s", job_id, queued["generation"], job["kind"])
    return queued
