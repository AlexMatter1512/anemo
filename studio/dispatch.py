"""Dispatch committed jobs from PostgreSQL to Temporal."""

import asyncio
import json
import logging
import os
from datetime import timedelta
from uuid import UUID

import psycopg
from psycopg.rows import DictRow
from temporalio.client import Client
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from project_repository import database


log = logging.getLogger(__name__)
CONTROL_QUEUE = "studio-control"
JOB_STEPS = {
    "import": ["import"], "analysis": ["analysis"], "track": ["track"],
    "video_motion": ["fish_motion"],
    "fish_motion": ["fish_motion"], "fish_search": ["fish_search"], "fish_sam": ["fish_sam"],
    "fish_detect": ["fish_detect"], "fish_identify": ["fish_identify"], "fish_identify_track": ["fish_identify_track"],
    "train": ["export", "train"],
}


def _pending_jobs() -> list[DictRow]:
    with database() as db:
        return db.execute(
            """
            SELECT id, generation, kind, params FROM jobs
            WHERE kind=ANY(%s) AND status='queued' AND dispatched=0
            ORDER BY created_at NULLS LAST, id LIMIT 32
            """,
            (list(JOB_STEPS),),
        ).fetchall()


def _pending_cancellations() -> list[DictRow]:
    with database() as db:
        return db.execute(
            "SELECT workflow_id, delivery_id FROM cancellations ORDER BY workflow_id LIMIT 32"
        ).fetchall()


def _acknowledge(job_id: str, generation: int, workflow_id: str) -> bool:
    with database(write=True) as db:
        updated = db.execute(
            """
            UPDATE jobs SET dispatched=1
            WHERE id=%s AND generation=%s AND status='queued' AND dispatched=0
            """,
            (job_id, generation),
        )
        if updated.rowcount:
            return True
        job = db.execute("SELECT generation, status FROM jobs WHERE id=%s", (job_id,)).fetchone()
        if job is None or job["generation"] != generation or job["status"] == "cancelled":
            # The first cancellation may have arrived while start_workflow was in flight.
            db.execute(
                """
                INSERT INTO cancellations (workflow_id) VALUES (%s)
                ON CONFLICT (workflow_id) DO UPDATE SET delivery_id=gen_random_uuid()
                """,
                (workflow_id,),
            )
        return False


def _acknowledge_cancellation(workflow_id: str, delivery_id: UUID) -> None:
    with database(write=True) as db:
        db.execute("DELETE FROM cancellations WHERE workflow_id=%s AND delivery_id=%s", (workflow_id, delivery_id))


async def _dispatch_cancellation(client: Client, cancellation: DictRow) -> None:
    workflow_id = cancellation["workflow_id"]
    outcome = "sent"
    try:
        await client.get_workflow_handle(workflow_id).cancel(rpc_timeout=timedelta(seconds=5))
    except RPCError as error:
        if error.status != RPCStatusCode.NOT_FOUND:
            raise
        outcome = "not_found"
    await asyncio.to_thread(_acknowledge_cancellation, workflow_id, cancellation["delivery_id"])
    log.info("Job cancellation dispatched workflow_id=%s outcome=%s", workflow_id, outcome)


async def _dispatch_job(client: Client, job: DictRow) -> None:
    job_id, generation = job["id"], job["generation"]
    kind = job["kind"]
    workflow_id = f"studio-{job_id}-{generation}"
    try:
        params = json.loads(job["params"])
    except (TypeError, ValueError):
        log.error("Invalid job parameters job_id=%s generation=%s kind=%s", job_id, generation, kind)
        return

    steps = JOB_STEPS[kind]
    settings = params.get("settings") if isinstance(params, dict) else None
    if kind in {"fish_identify", "fish_identify_track"} and isinstance(settings, dict) and settings.get("identification_provider"):
        steps = ["fish_identify_provider"]
    spec = {"id": job_id, "generation": generation, "kind": kind, "params": params, "steps": steps}
    outcome = "started"
    try:
        await client.start_workflow(
            "StudioJob", spec, id=workflow_id, task_queue=CONTROL_QUEUE,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE, rpc_timeout=timedelta(seconds=5),
        )
    except WorkflowAlreadyStartedError:
        outcome = "already_started"

    acknowledged = await asyncio.to_thread(_acknowledge, job_id, generation, workflow_id)
    log.info(
        "Job dispatch processed job_id=%s generation=%s kind=%s workflow_id=%s outcome=%s acknowledged=%s",
        job_id, generation, kind, workflow_id, outcome, acknowledged,
    )


async def dispatch_loop() -> None:
    address = os.environ.get("TEMPORAL_ADDRESS") or "127.0.0.1:7233"
    namespace = os.environ.get("TEMPORAL_NAMESPACE") or "default"
    client = None
    log.info("Job dispatcher started namespace=%s task_queue=%s", namespace, CONTROL_QUEUE)
    while True:
        delay = 0.4
        try:
            pending = await asyncio.to_thread(_pending_jobs)
            cancellations = await asyncio.to_thread(_pending_cancellations)
            if pending or cancellations:
                if client is None:
                    async with asyncio.timeout(5):
                        client = await Client.connect(address, namespace=namespace)
                for cancellation in cancellations:
                    await _dispatch_cancellation(client, cancellation)
                for job in pending:
                    await _dispatch_job(client, job)
        except psycopg.Error as error:
            delay = 3
            log.warning("Job dispatcher database request failed sqlstate=%s error_type=%s",
                        error.sqlstate, type(error).__name__)
        except (RPCError, OSError, RuntimeError, ValueError) as error:
            delay = 3
            client = None
            status = error.status.name if isinstance(error, RPCError) else None
            log.warning("Job dispatcher Temporal request failed rpc_status=%s error_type=%s",
                        status, type(error).__name__)
        await asyncio.sleep(delay)
