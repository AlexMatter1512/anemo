"""Read worker liveness from Temporal independently of available activity slots."""

import asyncio
import logging
import os
from datetime import UTC, datetime, timedelta

from anemo_domain.job_routing import HEARTBEAT_ID_PREFIX, ROLE_QUEUES, WORKER_HEARTBEAT
from fastapi import FastAPI
from temporalio.api.enums.v1 import WorkerStatus
from temporalio.api.workflowservice.v1 import ListWorkersRequest
from temporalio.client import Client
from temporalio.service import RPCError


logger = logging.getLogger(__name__)
type WorkerSnapshot = dict[str, int | None | dict[str, bool | None]]

UNKNOWN_WORKERS: WorkerSnapshot = {**dict.fromkeys(ROLE_QUEUES), "busy": dict.fromkeys(ROLE_QUEUES)}
_ROLES_BY_QUEUE = {queue: role for role, queue in ROLE_QUEUES.items()}
_STOPPING = {WorkerStatus.WORKER_STATUS_SHUTTING_DOWN, WorkerStatus.WORKER_STATUS_SHUTDOWN}


async def read_workers(client: Client) -> WorkerSnapshot:
    heartbeats = {}
    workers = {}
    page_token = b""
    while True:
        response = await client.workflow_service.list_workers(ListWorkersRequest(
            namespace=client.namespace, page_size=100, next_page_token=page_token,
        ))
        heartbeats.update((item.worker_heartbeat.worker_instance_key, item.worker_heartbeat)
                          for item in response.workers_info)
        workers.update((item.worker_instance_key, item) for item in response.workers)
        page_token = response.next_page_token
        if not page_token:
            break

    activity_slots: dict[str, list[bool | None]] = {role: [] for role in ROLE_QUEUES}
    unresolved = set()
    now = datetime.now(UTC)
    for key, worker in {**workers, **heartbeats}.items():
        role = _ROLES_BY_QUEUE.get(worker.task_queue)
        if role is None or worker.status in _STOPPING:
            continue
        heartbeat = heartbeats.get(key)
        if (worker.status != WorkerStatus.WORKER_STATUS_RUNNING or heartbeat is None
                or not heartbeat.HasField("heartbeat_time")):
            unresolved.add(role)
            continue
        age = now - heartbeat.heartbeat_time.ToDatetime(UTC)
        # Older Anemo workers still send the SDK's default one-minute heartbeat.
        fast_heartbeat = heartbeat.worker_identity.startswith(HEARTBEAT_ID_PREFIX)
        max_age = WORKER_HEARTBEAT * 4 if fast_heartbeat else timedelta(seconds=90)
        if age > max_age:
            continue
        slots = heartbeat.workflow_task_slots_info if role == "control" else heartbeat.activity_task_slots_info
        busy = None
        if slots.current_available_slots > 0:
            busy = False
        elif slots.current_used_slots > 0:
            busy = True
        activity_slots[role].append(busy)

    counts = {role: None if role in unresolved else len(slots) for role, slots in activity_slots.items()}
    busy_roles: dict[str, bool | None] = dict.fromkeys(ROLE_QUEUES)
    for role, slots in activity_slots.items():
        if role in unresolved:
            continue
        if False in slots:
            busy_roles[role] = False
        elif slots and all(slots):
            busy_roles[role] = True
    return {**counts, "busy": busy_roles}


async def watch_workers(app: FastAPI) -> None:
    address = os.environ.get("TEMPORAL_ADDRESS") or "127.0.0.1:7233"
    namespace = os.environ.get("TEMPORAL_NAMESPACE") or "default"
    client = None
    unavailable = False
    while True:
        try:
            async with asyncio.timeout(4):
                if client is None:
                    client = await Client.connect(address, namespace=namespace)
                app.state.worker_inventory = await read_workers(client)
        except (RPCError, RuntimeError, OSError, TimeoutError) as error:
            app.state.worker_inventory = UNKNOWN_WORKERS
            client = None
            if not unavailable:
                status = error.status.name if isinstance(error, RPCError) else None
                logger.warning("Temporal worker inventory unavailable namespace=%s rpc_status=%s error_type=%s",
                               namespace, status, type(error).__name__)
            unavailable = True
        else:
            if unavailable:
                logger.info("Temporal worker inventory restored namespace=%s", namespace)
            unavailable = False
        await asyncio.sleep(4)
