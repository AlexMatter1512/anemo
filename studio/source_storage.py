"""Store immutable video uploads in the private Azure Blob container."""

import hashlib
from collections.abc import Iterator
from itertools import chain
from typing import BinaryIO

from azure.core.exceptions import AzureError, ResourceNotFoundError

from azure_storage import StorageError as SourceStorageError
from azure_storage import blob_client

BLOCK_SIZE = 1024 * 1024


class EmptyUploadError(ValueError):
    pass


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

        with blob_client(key) as blob:
            blob.upload_blob(chunks(), overwrite=False, max_concurrency=1)
    except EmptyUploadError:
        raise
    except (AzureError, OSError, ValueError):
        raise SourceStorageError("Could not save the uploaded video to storage.") from None
    return digest.hexdigest()


def delete_source(key: str) -> None:
    """Remove a source whose video record did not commit."""
    try:
        with blob_client(key) as blob:
            blob.delete_blob()
    except ResourceNotFoundError:
        return
    except (AzureError, OSError, ValueError):
        raise SourceStorageError("Could not remove the unreferenced upload.") from None
