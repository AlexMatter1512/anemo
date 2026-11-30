"""Run each native compute attempt in a cancellable process group."""

import asyncio
import json
import os
import signal
import sys
from contextlib import nullcontext, suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from temporalio import activity
from temporalio.exceptions import ApplicationError

from shared import azure_storage, store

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
    azure_import = role == "cpu" and step == "import" and bool(azure_storage.connection_string())
    workspace = TemporaryDirectory(prefix="anemo-import-") if azure_import else nullcontext(store.artifact(key))
    with workspace as location:
        folder = Path(location)
        if not azure_import:
            folder.mkdir(parents=True)
        request = folder / "request.json"
        request.write_text(json.dumps({**spec, "key": key, "base": base, "worker_pid": os.getpid()}))

        with (folder / "worker.log").open("wb") as log:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-B",
                str(WORKER_DIR / "compute_runner.py"),
                role,
                str(request),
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
            failure_path = folder / "failure.json"
            if failure_path.is_file():
                failure = json.loads(failure_path.read_text())
                raise ApplicationError(failure["message"], non_retryable=failure["permanent"])
            raise ApplicationError(f"Worker process exited with code {process.returncode}")

    if azure_import:
        activity.logger.info("Compute completed step=%s storage=azure result_key=%s", step, key)
        return {"key": key, "storage": "azure"}
    activity.logger.info("Compute completed step=%s storage=local", step)
    return {"key": key}
