import argparse
import asyncio
import logging
import os
import socket
from datetime import timedelta

from temporalio.client import Client
from temporalio.runtime import Runtime, TelemetryConfig
from temporalio.worker import Worker

from compute_activity import compute
from control.activities import fail, publish
from control.model_inspection import InspectModelCheckpoint, PrepareFactoryModel
from control.workflows import ControlWorkerReady, ProbeVideo, StudioJob
from cpu.activities import cpu_worker_ready, probe_video
from ml.model_inspection import inspect_model_checkpoint, prepare_factory_model
from anemo_domain import store
from anemo_domain.job_routing import HEARTBEAT_ID_PREFIX, ROLE_QUEUES, WORKER_HEARTBEAT
from task_logging import TaskLoggingInterceptor, configure_logging

ROLE_TASKS = {
    "control": {
        "workflows": [ControlWorkerReady, ProbeVideo, StudioJob, InspectModelCheckpoint, PrepareFactoryModel],
        "activities": [publish, fail],
    },
    "cpu": {"activities": [cpu_worker_ready, probe_video, compute], "max_concurrent_activities": 2},
    "ml": {"activities": [compute, inspect_model_checkpoint, prepare_factory_model], "max_concurrent_activities": 1},
}


async def run(role: str) -> None:
    address = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    namespace = os.getenv("TEMPORAL_NAMESPACE", "default")
    task_queue = ROLE_QUEUES[role]
    identity = f"{HEARTBEAT_ID_PREFIX}{role}@{socket.gethostname()}:{os.getpid()}"
    if role == "control":
        store.init()
    runtime = Runtime(telemetry=TelemetryConfig(), worker_heartbeat_interval=WORKER_HEARTBEAT)
    client = await Client.connect(address, namespace=namespace, identity=identity, runtime=runtime)
    worker = Worker(
        client,
        task_queue=task_queue,
        interceptors=[TaskLoggingInterceptor()],
        default_heartbeat_throttle_interval=timedelta(seconds=2),
        max_heartbeat_throttle_interval=timedelta(seconds=3),
        **ROLE_TASKS[role],
    )

    logger = logging.getLogger(f"anemo-{role}")
    logger.info("Starting %s on %s (%s at %s)", identity, task_queue, namespace, address)
    await worker.run()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run an Anemo Temporal worker.")
    parser.add_argument("role", choices=ROLE_TASKS, help="worker role to run")
    args = parser.parse_args()

    configure_logging()
    try:
        asyncio.run(run(args.role))
    except KeyboardInterrupt:
        pass
