"""Upload and download private detector weights."""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack
from pathlib import PurePosixPath
from typing import Annotated
from urllib.parse import quote
from uuid import uuid4

import psycopg
from anyio import CancelScope
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

import azure_storage
import model_import
import model_repository
from project_repository import project_exists

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/api/projects/{project_id}/models/import", status_code=201)
async def import_model(
    project_id: str,
    file: Annotated[UploadFile, File()],
    name: Annotated[str | None, Form()] = None,
) -> dict:
    try:
        exists = await run_in_threadpool(project_exists, project_id)
    except psycopg.Error:
        logger.warning("Model import project lookup failed project_id=%r", project_id)
        raise HTTPException(503, "Could not read the project.") from None
    if not exists:
        raise HTTPException(404, "Project does not exist.")

    filename = PurePosixPath((file.filename or "").replace("\\", "/").replace("\0", ""))
    if filename.suffix.lower() != ".pt":
        raise HTTPException(422, "Choose an Ultralytics YOLO detector checkpoint (.pt).")
    label = (name if name is not None else filename.stem).strip()
    if not 1 <= len(label) <= 140 or "\0" in label:
        raise HTTPException(422, "Enter a model name between 1 and 140 characters.")

    model_id = uuid4().hex
    key = f"models/imports/{model_id}/weights.pt"
    await run_in_threadpool(model_import.upload_checkpoint, key, file.file)
    try:
        classes = await model_import.inspect_checkpoint(model_id, key)
        model = await run_in_threadpool(model_repository.register_import, project_id, model_id, label, key, classes)
    except (Exception, asyncio.CancelledError) as error:
        with CancelScope(shield=True):
            await run_in_threadpool(model_import.discard_checkpoint, model_id, key)
        if isinstance(error, psycopg.Error):
            logger.warning("Model import registration failed project_id=%s model_id=%s", project_id, model_id)
            raise HTTPException(503, "Could not register the validated model.") from None
        raise
    logger.info("Model imported project_id=%s model_id=%s class_count=%s", project_id, model_id, len(classes))
    return model


async def _open_download(project_id: str, model_id: str) -> AsyncIterator[tuple[azure_storage.BlobDownload, str]]:
    try:
        model = await run_in_threadpool(model_repository.resolve_download, project_id, model_id)
    except psycopg.Error:
        logger.warning("Checkpoint lookup failed project_id=%r model_id=%r", project_id, model_id)
        raise HTTPException(503, "Could not read the model.") from None

    context = ExitStack()
    try:
        try:
            try:
                blob = await run_in_threadpool(context.enter_context, azure_storage.open_blob(model.key))
            except FileNotFoundError:
                if not model.factory:
                    raise
                await model_import.prepare_factory_model(model_id, model.key)
                blob = await run_in_threadpool(context.enter_context, azure_storage.open_blob(model.key))
        except FileNotFoundError:
            raise HTTPException(404, "This model's checkpoint is missing from object storage.") from None
        except azure_storage.StorageError:
            logger.warning("Checkpoint open failed project_id=%r model_id=%r", project_id, model_id)
            raise HTTPException(503, "Could not open the checkpoint from storage.") from None
        yield blob, model.filename
    finally:
        with CancelScope(shield=True):
            await run_in_threadpool(context.close)


def _checkpoint_chunks(chunks: Iterator[bytes], model_id: str) -> Iterator[bytes]:
    try:
        yield from chunks
    except (FileNotFoundError, azure_storage.StorageError):
        logger.warning("Checkpoint stream interrupted model_id=%r", model_id)
        raise


@router.get("/api/projects/{project_id}/models/{model_id}/download")
def download_model(
    model_id: str,
    download: Annotated[tuple[azure_storage.BlobDownload, str], Depends(_open_download, scope="request")],
) -> StreamingResponse:
    blob, filename = download
    try:
        chunks = blob.download()
    except FileNotFoundError:
        raise HTTPException(404, "This model's checkpoint is missing from object storage.") from None
    except azure_storage.StorageError:
        logger.warning("Checkpoint download failed model_id=%r", model_id)
        raise HTTPException(503, "Could not download the checkpoint from storage.") from None
    return StreamingResponse(
        _checkpoint_chunks(chunks, model_id),
        media_type="application/octet-stream",
        headers={
            "Content-Length": str(blob.size),
            "Content-Disposition": f"attachment; filename*=utf-8''{quote(filename, safe='')}",
            "Cache-Control": "private, no-store",
        },
    )
