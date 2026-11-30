"""Run each native compute attempt in a cancellable process group."""

import asyncio
import os
import signal
import sys
from contextlib import suppress
from pathlib import Path

from temporalio import activity
from temporalio.exceptions import ApplicationError

from shared import store

WORKER_DIR = Path(__file__).resolve().parent
COMPUTE_ROLES = {"studio-cpu": "cpu", "studio-ml": "ml"}


async def _terminate(process: asyncio.subprocess.Process) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(process.wait(), timeout=4)
    except TimeoutError:
        pass
    # Native tools can outlive their process group leader.
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    await process.wait()


@activity.defn
async def compute(spec: dict) -> dict[str, str]:
    info = activity.info()
    role = COMPUTE_ROLES[info.task_queue]
    step = spec["step"]
    base = f"jobs/{spec['id']}/{spec['generation']}"
    key = f"{base}/{step}-{info.attempt}-{store.uid()}"
    folder = store.artifact(key)
    folder.mkdir(parents=True)
    store.write_json(
        f"{key}/request.json",
        {**spec, "key": key, "base": base, "worker_pid": os.getpid()},
    )

    with (folder / "worker.log").open("wb") as log:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            str(WORKER_DIR / "compute_runner.py"),
            role,
            str(folder / "request.json"),
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        try:
            while process.returncode is None:
                if info.heartbeat_timeout:
                    activity.heartbeat(step)
                try:
                    await asyncio.wait_for(process.wait(), timeout=1)
                except TimeoutError:
                    pass
        finally:
            await _terminate(process)

    if process.returncode:
        activity.logger.warning("Compute exited step=%s status=%s", step, process.returncode)
        if (folder / "failure.json").is_file():
            failure = store.read_json(f"{key}/failure.json")
            raise ApplicationError(failure["message"], non_retryable=failure["permanent"])
        raise ApplicationError(f"Worker process exited with code {process.returncode}")

    activity.logger.info("Compute completed step=%s", step)
    return {"key": key}
