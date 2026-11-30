"""Access artifacts in Studio's private Azure Blob container."""

import os

from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.storage.blob import BlobClient


class StorageError(RuntimeError):
    pass


def blob_client(key: str) -> BlobClient:
    connection = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not connection:
        raise StorageError("Video storage is not configured.")
    return BlobClient.from_connection_string(
        connection,
        container_name=os.environ.get("STUDIO_AZURE_CONTAINER") or "anemo",
        blob_name=key,
        logging_enable=False,
    )


def read_blob(key: str) -> bytes:
    failure = "Could not read the artifact from storage."
    try:
        with blob_client(key) as blob:
            return blob.download_blob().readall()
    except ResourceNotFoundError as error:
        if getattr(error, "error_code", None) in (None, "BlobNotFound"):
            raise FileNotFoundError("The artifact does not exist.") from None
        raise StorageError(failure) from None
    except (AzureError, OSError, ValueError):
        raise StorageError(failure) from None
