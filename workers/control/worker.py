import asyncio
import logging
import os
import socket

from temporalio.client import Client
from temporalio.worker import Worker

from workflows import ControlWorkerReady

TASK_QUEUE = "studio-control"


async def main() -> None:
    address = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    namespace = os.getenv("TEMPORAL_NAMESPACE", "default")
    identity = f"anemo-control@{socket.gethostname()}:{os.getpid()}"
    client = await Client.connect(address, namespace=namespace, identity=identity)
    worker = Worker(client, task_queue=TASK_QUEUE, workflows=[ControlWorkerReady])

    logging.info("Starting %s on %s (%s at %s)", identity, TASK_QUEUE, namespace, address)
    await worker.run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
