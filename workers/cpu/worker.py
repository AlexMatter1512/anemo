import asyncio
import logging
import os
import socket
import time
from typing import Any

from temporalio import activity
from temporalio.client import Client
from temporalio.worker import ActivityInboundInterceptor, ExecuteActivityInput, Interceptor, Worker

from activities import cpu_worker_ready

TASK_QUEUE = "studio-cpu"
logger = logging.getLogger("anemo-cpu")


class ActivityStartLogger(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        activity.logger.info("Activity started activity_run_id=%s", activity.info().activity_run_id)
        return await super().execute_activity(input)


class TaskLoggingInterceptor(Interceptor):
    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return ActivityStartLogger(next)


async def main() -> None:
    address = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    namespace = os.getenv("TEMPORAL_NAMESPACE", "default")
    identity = f"anemo-cpu@{socket.gethostname()}:{os.getpid()}"
    client = await Client.connect(address, namespace=namespace, identity=identity)
    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        activities=[cpu_worker_ready],
        interceptors=[TaskLoggingInterceptor()],
    )

    logger.info("Starting %s on %s (%s at %s)", identity, TASK_QUEUE, namespace, address)
    await worker.run()


if __name__ == "__main__":
    formatter = logging.Formatter(
        "%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
