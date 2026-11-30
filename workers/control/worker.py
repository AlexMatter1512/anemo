import asyncio
import logging
import os
import socket
import time
from typing import Any

from temporalio import workflow
from temporalio.client import Client
from temporalio.worker import (
    ExecuteWorkflowInput,
    Interceptor,
    Worker,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
)

from workflows import ControlWorkerReady

TASK_QUEUE = "studio-control"
logger = logging.getLogger("anemo-control")


class WorkflowStartLogger(WorkflowInboundInterceptor):
    async def execute_workflow(self, input: ExecuteWorkflowInput) -> Any:
        workflow.logger.info("Workflow started")
        return await super().execute_workflow(input)


class TaskLoggingInterceptor(Interceptor):
    def workflow_interceptor_class(
        self, input: WorkflowInterceptorClassInput
    ) -> type[WorkflowInboundInterceptor]:
        return WorkflowStartLogger


async def main() -> None:
    address = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    namespace = os.getenv("TEMPORAL_NAMESPACE", "default")
    identity = f"anemo-control@{socket.gethostname()}:{os.getpid()}"
    client = await Client.connect(address, namespace=namespace, identity=identity)
    worker = Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[ControlWorkerReady],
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
