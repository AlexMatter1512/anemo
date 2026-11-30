import asyncio
import logging
import os
import socket

from temporalio.client import Client
from temporalio.worker import Worker

from activities import cpu_worker_ready

TASK_QUEUE = "studio-cpu"


async def main() -> None:
    address = os.getenv("TEMPORAL_ADDRESS", "127.0.0.1:7233")
    namespace = os.getenv("TEMPORAL_NAMESPACE", "default")
    identity = f"anemo-cpu@{socket.gethostname()}:{os.getpid()}"
    client = await Client.connect(address, namespace=namespace, identity=identity)
    worker = Worker(client, task_queue=TASK_QUEUE, activities=[cpu_worker_ready])

    logging.info("Starting %s on %s (%s at %s)", identity, TASK_QUEUE, namespace, address)
    await worker.run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
