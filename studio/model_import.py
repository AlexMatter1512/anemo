"""Store uploaded checkpoints and request remote validation."""

import asyncio
import logging
import os
from datetime import timedelta
from typing import BinaryIO
from uuid import uuid4

import psycopg
from azure.core.exceptions import AzureError, ResourceNotFoundError
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError

import azure_storage
import model_repository
from project_repository import ProjectProblem

logger = logging.getLogger(__name__)


def upload_checkpoint(key: str, data: BinaryIO) -> None:
    try:
        if not data.read(1):
            raise ProjectProblem(422, "The checkpoint is empty.")
        data.seek(0)
        with azure_storage.blob_client(key) as blob:
            blob.upload_blob(data, overwrite=False, max_concurrency=1)
    except (AzureError, azure_storage.StorageError, OSError, ValueError):
        raise ProjectProblem(503, "Could not save the model to storage.") from None


def discard_checkpoint(model_id: str, key: str) -> None:
    try:
        if model_repository.checkpoint_referenced(key):
            return
    except psycopg.Error as error:
        logger.warning("Checkpoint retained after database check failed model_id=%s error_type=%s",
                       model_id, type(error).__name__)
        return

    try:
        with azure_storage.blob_client(key) as blob:
            blob.delete_blob()
    except ResourceNotFoundError:
        pass
    except (AzureError, azure_storage.StorageError, OSError, ValueError) as error:
        logger.warning("Checkpoint cleanup failed model_id=%s error_type=%s", model_id, type(error).__name__)


async def _run_checkpoint_workflow(workflow: str, argument: str, workflow_id: str, result_type: type):
    address = os.environ.get("TEMPORAL_ADDRESS") or "127.0.0.1:7233"
    namespace = os.environ.get("TEMPORAL_NAMESPACE") or "default"
    try:
        async with asyncio.timeout(5):
            client = await Client.connect(address, namespace=namespace)
        handle = await client.start_workflow(
            workflow, argument, id=workflow_id, task_queue="studio-control", result_type=result_type,
            execution_timeout=timedelta(seconds=155), rpc_timeout=timedelta(seconds=5),
        )
        async with asyncio.timeout(160):
            return await handle.result()
    except WorkflowFailureError as error:
        cause = error.cause
        while getattr(cause, "cause", None):
            cause = cause.cause
        if workflow == "InspectModelCheckpoint" and isinstance(cause, ApplicationError):
            if cause.type == "InvalidCheckpoint":
                raise ProjectProblem(422, "Could not open this file as an Ultralytics YOLO object detector. "
                                          "Choose a compatible detection checkpoint in .pt format.") from None
            if cause.type == "CheckpointTimeout":
                raise ProjectProblem(422, "The model could not be loaded within two minutes.") from None
        logger.warning("Checkpoint workflow failed workflow_id=%s error_type=%s", workflow_id, type(cause).__name__)
    except (RPCError, OSError, RuntimeError, ValueError) as error:
        logger.warning("Checkpoint workflow unavailable workflow_id=%s error_type=%s",
                       workflow_id, type(error).__name__)
    raise ProjectProblem(503, "The ML worker could not prepare the checkpoint.") from None


async def inspect_checkpoint(model_id: str, key: str) -> list[str]:
    classes = await _run_checkpoint_workflow("InspectModelCheckpoint", key, f"studio-inspect-model-{model_id}", list[str])
    if not isinstance(classes, list) or not classes or any(not isinstance(name, str) or not name for name in classes):
        raise ProjectProblem(503, "The ML worker returned invalid checkpoint metadata.")
    return classes


async def prepare_factory_model(model_id: str, key: str) -> None:
    result = await _run_checkpoint_workflow(
        "PrepareFactoryModel", model_id, f"studio-prepare-model-{model_id}-{uuid4().hex}", str,
    )
    if result != key:
        raise ProjectProblem(503, "The ML worker returned an unexpected checkpoint reference.")
