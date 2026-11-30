"""Run checkpoint validation and factory weight preparation in isolated subprocesses."""

import asyncio
import json
import os
import re
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from azure.core.exceptions import ResourceExistsError
from temporalio import activity
from temporalio.exceptions import ApplicationError

from compute_activity import _terminate
from compute_runner import _watch_worker
from anemo_domain import azure_storage
from anemo_domain.store import BUILTIN_IDS, MEGAFISH_ID

WORKER_DIR = Path(__file__).resolve().parents[1]
CHECKPOINT_TIMEOUT = 120
INVALID_CHECKPOINT = 2
WORKER_UNAVAILABLE = 3


async def _run_checkpoint_tool(operation: str, argument: str, scratch: Path) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-B", "-m", "ml.model_inspection", operation, argument, str(scratch), str(os.getpid()),
        cwd=WORKER_DIR,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
        env={
            **os.environ,
            "ULTRALYTICS_SAFE_LOAD": "true",
            "TORCH_FORCE_WEIGHTS_ONLY_LOAD": "1",
            "YOLO_AUTOINSTALL": "false",
            "YOLO_OFFLINE": "true",
            "CUDA_VISIBLE_DEVICES": "",
            "OMP_NUM_THREADS": "1",
        },
    )
    try:
        try:
            status = await asyncio.wait_for(process.wait(), timeout=CHECKPOINT_TIMEOUT)
        except TimeoutError:
            raise ApplicationError(
                "Checkpoint processing exceeded its time limit.",
                type="CheckpointTimeout",
                non_retryable=True,
            ) from None
    finally:
        await _terminate(process)

    if status == INVALID_CHECKPOINT:
        raise ApplicationError(
            "Could not load the checkpoint as a YOLO object detector.",
            type="InvalidCheckpoint",
            non_retryable=True,
        )
    if status != 0:
        activity.logger.warning("Checkpoint subprocess failed operation=%s status=%s", operation, status)
        raise ApplicationError(
            "The ML worker could not prepare the checkpoint.",
            type="CheckpointUnavailable",
            non_retryable=True,
        )


@activity.defn
async def inspect_model_checkpoint(key: str) -> list[str]:
    if not re.fullmatch(r"models/imports/[0-9a-f]{32}/weights\.pt", key):
        raise ApplicationError("Invalid checkpoint reference.", type="InvalidCheckpoint", non_retryable=True)
    with TemporaryDirectory(prefix="anemo-checkpoint-") as directory:
        path = Path(directory)
        await _run_checkpoint_tool("inspect", key, path)
        classes = json.loads((path / "summary.json").read_text())["classes"]
        activity.logger.info("Detector checkpoint validated classes=%s", len(classes))
        return classes


def _factory_key(model_id: str) -> str:
    extension = "onnx" if model_id == MEGAFISH_ID else "pt"
    return f"models/{model_id}.{extension}"


@activity.defn
async def prepare_factory_model(model_id: str) -> str:
    if model_id not in BUILTIN_IDS:
        raise ApplicationError("Unknown factory detector.", type="CheckpointUnavailable", non_retryable=True)
    with TemporaryDirectory(prefix="anemo-factory-model-") as directory:
        await _run_checkpoint_tool("factory", model_id, Path(directory))
    activity.logger.info("Factory checkpoint available model_id=%s", model_id)
    return _factory_key(model_id)


def _inspect(key: str, scratch: Path, connection: str) -> int:
    weights = scratch / "weights.pt"
    with azure_storage.artifact_container(connection=connection) as container:
        azure_storage.download_file(key, weights, container=container)
    from .inspect_checkpoint import inspect

    try:
        inspect(weights)
    except ImportError:
        return WORKER_UNAVAILABLE
    except Exception:
        return INVALID_CHECKPOINT
    return 0


def _publish_factory(model_id: str, connection: str) -> int:
    from .assets import builtin_checkpoint

    key = _factory_key(model_id)
    if model_id == MEGAFISH_ID:
        from .fish_detector import verified_weights_path

        path = verified_weights_path()
    else:
        path = builtin_checkpoint(key)
    if path is None:
        return WORKER_UNAVAILABLE

    with azure_storage.artifact_container(connection=connection) as container, path.open("rb") as stream:
        try:
            container.upload_blob(key, stream, overwrite=False, max_concurrency=1)
        except ResourceExistsError:
            pass
    return 0


def _main(operation: str, argument: str, scratch: Path, worker_pid: int) -> int:
    threading.Thread(target=_watch_worker, args=(worker_pid,), daemon=True).start()
    connection = azure_storage.connection_string()
    if not connection:
        return WORKER_UNAVAILABLE
    try:
        if operation == "inspect":
            return _inspect(argument, scratch, connection)
        if operation == "factory":
            return _publish_factory(argument, connection)
    except Exception:
        return WORKER_UNAVAILABLE
    return WORKER_UNAVAILABLE


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1], sys.argv[2], Path(sys.argv[3]), int(sys.argv[4])))
