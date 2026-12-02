"""Access artifacts in Studio's private Azure Blob container."""

import json
import os
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field

from azure.core import MatchConditions
from azure.core.exceptions import AzureError, ResourceNotFoundError
from azure.storage.blob import BlobClient, ContainerClient, ContentSettings

DOWNLOAD_CHUNK_SIZE = 1024 * 1024


class StorageError(RuntimeError):
    pass


def _storage_configuration() -> tuple[str, str]:
    connection = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not connection:
        raise StorageError("Video storage is not configured.")
    return connection, os.environ.get("STUDIO_AZURE_CONTAINER") or "anemo"


def container_client() -> ContainerClient:
    connection, container = _storage_configuration()
    return ContainerClient.from_connection_string(connection, container_name=container, logging_enable=False)


def blob_client(key: str, **options) -> BlobClient:
    connection, container = _storage_configuration()
    return BlobClient.from_connection_string(
        connection,
        container_name=container,
        blob_name=key,
        logging_enable=False,
        **options,
    )


@contextmanager
def _read_errors() -> Iterator[None]:
    failure = "Could not read the artifact from storage."
    try:
        yield
    except ResourceNotFoundError as error:
        if getattr(error, "error_code", None) in (None, "BlobNotFound"):
            raise FileNotFoundError("The artifact does not exist.") from None
        raise StorageError(failure) from None
    except (AzureError, OSError, ValueError):
        raise StorageError(failure) from None


def read_blob(key: str) -> bytes:
    with _read_errors(), blob_client(key) as blob:
        return blob.download_blob().readall()


def write_json(key: str, value: object) -> None:
    data = json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8")
    try:
        with blob_client(key) as blob:
            blob.upload_blob(data, overwrite=False, content_settings=ContentSettings(content_type="application/json"))
    except (AzureError, OSError, ValueError):
        raise StorageError("Could not save the artifact to storage.") from None


def delete_blob(key: str) -> None:
    try:
        with blob_client(key) as blob:
            blob.delete_blob()
    except ResourceNotFoundError:
        return
    except (AzureError, OSError, ValueError):
        raise StorageError("Could not remove the artifact from storage.") from None


def _download_chunks(chunks: Iterator[bytes]) -> Iterator[bytes]:
    with _read_errors():
        yield from chunks


@dataclass(frozen=True, slots=True)
class BlobDownload:
    _blob: BlobClient
    size: int
    _etag: str
    metadata: Mapping[str, str] = field(default_factory=dict)

    @property
    def etag(self) -> str:
        return self._etag if self._etag.startswith('"') else f'"{self._etag}"'

    def download(self, *, offset: int = 0, length: int | None = None) -> Iterator[bytes]:
        """Start the read before returning its remaining chunks to the caller."""
        if self.size == 0 or length == 0:
            return iter(())
        with _read_errors():
            download = self._blob.download_blob(
                offset=offset,
                length=length,
                etag=self._etag,
                match_condition=MatchConditions.IfNotModified,
                max_concurrency=1,
                decompress=False,
            )
            return _download_chunks(download.chunks())


@contextmanager
def open_blob(key: str) -> Iterator[BlobDownload]:
    """Keep the Blob client open for a bounded, revision-pinned download."""
    with ExitStack() as stack:
        with _read_errors():
            blob = stack.enter_context(blob_client(
                key,
                max_single_get_size=DOWNLOAD_CHUNK_SIZE,
                max_chunk_get_size=DOWNLOAD_CHUNK_SIZE,
            ))
            properties = blob.get_blob_properties()
        if properties.size is None or not properties.etag:
            raise StorageError("Could not read the artifact's size or ETag from storage.")
        yield BlobDownload(blob, properties.size, properties.etag, properties.metadata or {})
