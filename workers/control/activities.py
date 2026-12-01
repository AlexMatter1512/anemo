"""Publish worker outputs for the active job generation."""

import asyncio
import json
from collections.abc import Callable

from temporalio import activity
from temporalio.exceptions import ApplicationError

from anemo_domain import azure_storage
from anemo_domain import store as s

from anemo_domain import fish_builder, fish_identification, fish_steps


async def _run_db_activity(operation: Callable[[dict], None], spec: dict) -> None:
    task = asyncio.create_task(asyncio.to_thread(operation, spec))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        # The connection belongs to the thread. Let its transaction finish before returning.
        await asyncio.gather(task, return_exceptions=True)
        raise


def _active_job(db, spec):
    return db.execute(
        """SELECT * FROM jobs WHERE id=%s AND generation=%s
           AND status IN ('queued','running')""",
        (spec["id"], spec["generation"]),
    ).fetchone()


def _cancel_superseded(db, job, reason):
    db.execute("UPDATE jobs SET status='cancelled',error=%s WHERE id=%s", (reason, job["id"]))
    activity.logger.info(
        "Skipped superseded job result job_id=%s generation=%s kind=%s",
        job["id"], job["generation"], job["kind"],
    )


@activity.defn
async def publish(spec: dict) -> None:
    await _run_db_activity(_publish, spec)


def _publish(spec: dict) -> None:
    output = spec["output"]
    key = output["key"]
    summary = None
    if output.get("storage") == "azure":
        with s.database() as db:
            if _active_job(db, spec) is None:
                activity.logger.info(
                    "Skipped result for inactive job job_id=%s generation=%s", spec["id"], spec["generation"],
                )
                return
        connection = azure_storage.connection_string()
        if not connection:
            raise ApplicationError("Azure storage is not configured on the control worker.", non_retryable=True)
        summary = azure_storage.read_json(f"{key}/summary.json", connection=connection)

    with s.database(write=True) as db:
        job = _active_job(db, spec)
        if job is None:
            activity.logger.info(
                "Skipped result for inactive job job_id=%s generation=%s", spec["id"], spec["generation"],
            )
            return

        if summary is None:
            summary = s.read_json(f"{key}/summary.json")
        params = spec["params"]
        kind = job["kind"]
        if kind == "import":
            db.execute(
                """UPDATE videos SET media_key=%s,status='ready',width=%s,height=%s,frame_count=%s,duration=%s
                   WHERE id=%s""",
                (
                    key, summary["width"], summary["height"], summary["frame_count"],
                    summary["duration"], job["video_id"],
                ),
            )
        elif kind in fish_builder.JOB_STAGES:
            build = s.one(db, "fish_builds", params["build_id"])
            if build["job_id"] != job["id"] or build["status"] != fish_builder.JOB_STAGES[kind]:
                _cancel_superseded(db, job, "Superseded fish build stage")
                return
            if kind == "fish_detect":
                fish_builder.after_detection(db, build, key, user_id=job["user_id"])
            elif kind == "fish_identify":
                fish_builder.after_identification(db, build, key)
            elif kind == "fish_motion":
                fish_steps.after_motion(db, build, key)
            else:
                fish_steps.after_search(db, build, params, key)
        elif kind == "track":
            annotation = db.execute(
                "SELECT * FROM annotations WHERE video_id=%s", (job["video_id"],),
            ).fetchone()
            if annotation["revision"] != params["revision"] or annotation["active_track"] != job["id"]:
                _cancel_superseded(db, job, "Superseded by newer annotations")
                return
            # A preview of an already propagated revision must preserve the complete mask set.
            if params["mode"] == "propagate" or annotation["tracked_revision"] != annotation["revision"]:
                db.execute(
                    "UPDATE annotations SET masks_key=%s,tracked_revision=%s WHERE video_id=%s",
                    (
                        f"{key}/masks.json",
                        params["revision"] if params["mode"] == "propagate" else None,
                        job["video_id"],
                    ),
                )
        elif kind == "fish_identify_track" and not fish_identification.current_job(db, job):
            _cancel_superseded(db, job, "Track evidence superseded")
            return
        elif kind == "train":
            db.execute(
                "INSERT INTO models VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    job["id"], job["project_id"], params["name"], f"{key}/best.pt",
                    json.dumps(summary["names"]), job["model_id"], json.dumps(params["dataset_ids"]),
                    json.dumps(summary["metrics"]), s.now(),
                ),
            )
        db.execute(
            "UPDATE jobs SET status='completed',result_key=%s,error=NULL,dispatched=1 WHERE id=%s",
            (key, job["id"]),
        )

    activity.logger.info(
        "Published job result job_id=%s generation=%s kind=%s", job["id"], job["generation"], kind,
    )


@activity.defn
async def fail(spec: dict) -> None:
    await _run_db_activity(_fail, spec)


def _fail(spec: dict) -> None:
    with s.database(write=True) as db:
        job = _active_job(db, spec)
        if job is None:
            activity.logger.info(
                "Skipped failure for inactive job job_id=%s generation=%s", spec["id"], spec["generation"],
            )
            return

        db.execute("UPDATE jobs SET status='failed',error=%s WHERE id=%s", (spec["error"], job["id"]))
        kind = job["kind"]
        if kind == "import":
            db.execute("UPDATE videos SET status='failed' WHERE id=%s", (job["video_id"],))
        elif kind in fish_builder.JOB_STAGES:
            fish_builder.job_status(db, job, "failed", spec["error"])

    activity.logger.warning(
        "Recorded job failure job_id=%s generation=%s kind=%s", job["id"], job["generation"], kind,
    )
