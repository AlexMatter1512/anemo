"""Store immutable video uploads in the private Azure Blob container."""

import hashlib
import os
from collections.abc import Iterator
from itertools import chain
from typing import BinaryIO

from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.storage.blob import BlobClient

BLOCK_SIZE = 1024 * 1024


class EmptyUploadError(ValueError):
    pass


class SourceStorageError(RuntimeError):
    pass


def _blob(key: str) -> BlobClient:
    connection = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not connection:
        raise SourceStorageError("Video storage is not configured.")
    return BlobClient.from_connection_string(
        connection,
        container_name=os.environ.get("STUDIO_AZURE_CONTAINER") or "anemo",
        blob_name=key,
        logging_enable=False,
    )


def write_source(key: str, upload: BinaryIO) -> str:
    """Upload a nonempty source by blocks and return its SHA-256."""
    digest = hashlib.sha256()
    try:
        first = upload.read(BLOCK_SIZE)
        if not first:
            raise EmptyUploadError("The uploaded video is empty.")

        def chunks() -> Iterator[bytes]:
            for chunk in chain((first,), iter(lambda: upload.read(BLOCK_SIZE), b"")):
                digest.update(chunk)
                yield chunk

        with _blob(key) as blob:
            blob.upload_blob(chunks(), overwrite=False, max_concurrency=1)
    except EmptyUploadError:
        raise
    except (AzureError, OSError, ValueError):
        raise SourceStorageError("Could not save the uploaded video to storage.") from None
    return digest.hexdigest()


def delete_source(key: str) -> None:
    """Remove a source whose video record did not commit."""
    try:
        with _blob(key) as blob:
            blob.delete_blob()
    except ResourceNotFoundError:
        return
    except (AzureError, OSError, ValueError):
        raise SourceStorageError("Could not remove the unreferenced upload.") from None
