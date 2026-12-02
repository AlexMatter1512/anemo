"""List and serve project documents from Studio's private Azure Blob container."""

import logging
import re
from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated, Literal
from urllib.parse import quote, unquote
from uuid import uuid4

import psycopg
from azure.core.exceptions import AzureError
from azure.storage.blob import ContentSettings
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import azure_storage
import project_repository

router = APIRouter()
logger = logging.getLogger(__name__)
PROJECT_DOCUMENTS = "/api/projects/{project_id}/documents"
PROJECT_ID = re.compile(r"[a-zA-Z0-9_-]{1,120}")
DOCUMENT_ID = re.compile(r"[0-9a-f]{32}")
KINDS = {".html": "html", ".pdf": "pdf", ".ipynb": "ipynb"}
PRIVATE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
PREVIEW_CSP = (
    "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


class Document(BaseModel):
    id: str
    name: str
    kind: Literal["html", "pdf", "ipynb"]
    uploaded_at: datetime


def _metadata_name(metadata: Mapping[str, str]) -> str:
    return unquote(metadata.get("filename", ""), errors="strict")


def _project_prefix(project_id: str) -> str:
    if not PROJECT_ID.fullmatch(project_id):
        raise HTTPException(404, "Project does not exist.")
    try:
        exists = project_repository.project_exists(project_id)
    except psycopg.Error:
        logger.warning("Document project lookup failed project_id=%s status=503", project_id)
        raise HTTPException(503, "Could not read the project.") from None
    if not exists:
        raise HTTPException(404, "Project does not exist.")
    return f"documents/{project_id}/"


@router.get(PROJECT_DOCUMENTS)
def list_documents(project_id: str) -> list[Document]:
    prefix = _project_prefix(project_id)
    documents = []
    try:
        with azure_storage.container_client() as container:
            for blob in container.list_blobs(name_starts_with=prefix, include=["metadata"]):
                document_id = blob.name.removeprefix(prefix)
                if not DOCUMENT_ID.fullmatch(document_id):
                    continue
                name = _metadata_name(blob.metadata or {})
                kind = KINDS.get(PurePosixPath(name).suffix.lower())
                uploaded_at = blob.creation_time or blob.last_modified
                if kind and uploaded_at:
                    documents.append(Document(id=document_id, name=name, kind=kind, uploaded_at=uploaded_at))
    except (AzureError, azure_storage.StorageError, OSError, ValueError):
        logger.warning("Document list failed project_id=%s status=503", project_id)
        raise HTTPException(503, "Could not read the document library.") from None
    return sorted(documents, key=lambda document: (document.uploaded_at, document.id), reverse=True)


@router.post(PROJECT_DOCUMENTS, status_code=201)
def upload_document(project_id: str, file: Annotated[UploadFile, File()], request: Request) -> Document:
    prefix = _project_prefix(project_id)
    filename = PurePosixPath((file.filename or "").replace("\\", "/"))
    name = filename.name
    kind = KINDS.get(filename.suffix.lower())
    if kind is None:
        raise HTTPException(422, "Choose an HTML, PDF, or Jupyter notebook file (.html, .pdf, or .ipynb).")
    if len(name) > 255 or any(ord(char) < 32 or ord(char) == 127 for char in name):
        raise HTTPException(422, "Choose a file with a valid name up to 255 characters.")
    if not file.file.read(1):
        raise HTTPException(422, "The uploaded document is empty.")
    file.file.seek(0)
    document_id = uuid4().hex
    try:
        with azure_storage.blob_client(prefix + document_id) as blob:
            properties = blob.upload_blob(
                file.file, length=file.size, overwrite=False, max_concurrency=1,
                metadata={"filename": quote(name, safe="")},
                content_settings=ContentSettings(content_type="application/octet-stream"),
            )
    except (AzureError, azure_storage.StorageError, OSError, ValueError):
        logger.warning("Document upload failed project_id=%s document_id=%s kind=%s status=503",
                       project_id, document_id, kind)
        raise HTTPException(503, "Could not save the document to storage.") from None
    logger.info("Document uploaded user_id=%s project_id=%s document_id=%s kind=%s status=201",
                request.state.user.id, project_id, document_id, kind)
    # The newly created blob's Last-Modified is the time of this upload.
    return Document(id=document_id, name=name, kind=kind, uploaded_at=properties["last_modified"])


def _open_document(project_id: str, document_id: str) -> Iterator[tuple[azure_storage.BlobDownload, str]]:
    if not DOCUMENT_ID.fullmatch(document_id):
        raise HTTPException(404, "Document does not exist.")
    prefix = _project_prefix(project_id)
    with ExitStack() as stack:
        try:
            blob = stack.enter_context(azure_storage.open_blob(prefix + document_id))
            name = _metadata_name(blob.metadata)
        except FileNotFoundError:
            raise HTTPException(404, "Document does not exist.") from None
        except (azure_storage.StorageError, UnicodeError):
            logger.warning("Document lookup failed project_id=%s document_id=%s status=503", project_id, document_id)
            raise HTTPException(503, "Could not read the document from storage.") from None
        if PurePosixPath(name).suffix.lower() not in KINDS:
            raise HTTPException(404, "Document does not exist.")
        yield blob, name


OpenDocument = Annotated[tuple[azure_storage.BlobDownload, str], Depends(_open_document, scope="request")]


def _stream_chunks(chunks: Iterator[bytes], project_id: str, document_id: str) -> Iterator[bytes]:
    try:
        yield from chunks
    except (FileNotFoundError, azure_storage.StorageError):
        logger.warning("Document stream interrupted project_id=%s document_id=%s", project_id, document_id)
        raise


def _stream(
    project_id: str, document_id: str, blob: azure_storage.BlobDownload, headers: dict[str, str],
) -> StreamingResponse:
    try:
        chunks = blob.download()
    except FileNotFoundError:
        raise HTTPException(404, "Document does not exist.") from None
    except azure_storage.StorageError:
        logger.warning("Document read failed project_id=%s document_id=%s status=503", project_id, document_id)
        raise HTTPException(503, "Could not read the document from storage.") from None
    return StreamingResponse(
        _stream_chunks(chunks, project_id, document_id),
        headers={**PRIVATE_HEADERS, "Content-Length": str(blob.size), **headers},
    )


@router.get(PROJECT_DOCUMENTS + "/{document_id}/download", response_class=StreamingResponse)
def download_document(project_id: str, document_id: str, document: OpenDocument) -> StreamingResponse:
    blob, name = document
    return _stream(project_id, document_id, blob, {
        "Content-Type": "application/octet-stream",
        "Content-Disposition": f"attachment; filename*=utf-8''{quote(name, safe='')}",
    })


@router.get("/documents/{project_id}/{document_id}", response_class=StreamingResponse)
def share_document(project_id: str, document_id: str, document: OpenDocument) -> StreamingResponse:
    blob, name = document
    if PurePosixPath(name).suffix.lower() != ".html":
        return download_document(project_id, document_id, document)
    return _stream(project_id, document_id, blob, {
        "Content-Type": "text/html",
        "Content-Security-Policy": PREVIEW_CSP,
        "Referrer-Policy": "no-referrer",
    })
