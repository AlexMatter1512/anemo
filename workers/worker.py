import argparse
import asyncio
import logging
import os
import socket

from temporalio.client import Client
from temporalio.worker import Worker

from control.workflows import ControlWorkerReady
from cpu.activities import cpu_worker_ready, probe_video
from task_logging import TaskLoggingInterceptor, configure_logging

ROLE_TASKS = {
    "control": {"workflows": [ControlWorkerReady]},
    "cpu": {"activities": [cpu_worker_ready, probe_video]},
}


async def run(role: str) -> None:
    address = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    namespace = os.getenv("TEMPORAL_NAMESPACE", "default")
    task_queue = f"studio-{role}"
    identity = f"anemo-{role}@{socket.gethostname()}:{os.getpid()}"
    client = await Client.connect(address, namespace=namespace, identity=identity)
    worker = Worker(
        client,
        task_queue=task_queue,
        interceptors=[TaskLoggingInterceptor()],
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
