"""Open seekable artifacts from the configured private Azure Blob container."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import BinaryIO

from azure.core.exceptions import (
    AzureError,
    ClientAuthenticationError,
    HttpResponseError,
    ResourceNotFoundError,
)


def connection_string() -> str | None:
    return os.environ.get("AZURE_STORAGE_CONNECTION_STRING")


def _container_name() -> str:
    return os.environ.get("STUDIO_AZURE_CONTAINER") or "anemo"


def _validate_key(key: str) -> None:
    if any(part in ("", ".", "..") for part in key.split("/")) or "\x00" in key:
        raise ValueError("Invalid Azure artifact key.")


@contextmanager
def _storage_errors(operation: str) -> Iterator[None]:
    try:
        yield
    except ResourceNotFoundError:
        raise FileNotFoundError("The Azure artifact or its container was not found.") from None
    except AzureError as error:
        if isinstance(error, ClientAuthenticationError) or (
            isinstance(error, HttpResponseError) and error.status_code in (401, 403)
        ):
            raise ValueError("Azure Blob Storage denied access to the artifact.") from None
        raise OSError(f"Could not {operation} the Azure artifact.") from None


@contextmanager
def open_blob(key: str, *, connection: str) -> Iterator[BinaryIO]:
    """Open an existing blob as a seekable stream with bounded read-ahead."""
    from adlfs import AzureBlobFileSystem

    _validate_key(key)
    with _storage_errors("open"):
        try:
            filesystem = AzureBlobFileSystem(connection_string=connection, max_concurrency=1)
            stream = filesystem.open(f"{_container_name()}/{key}", "rb", block_size=1024 * 1024, cache_type="readahead")
        except FileNotFoundError:
            raise FileNotFoundError("The Azure artifact or its container was not found.") from None
        except ValueError:
            raise ValueError("Invalid Azure Blob Storage configuration.") from None
    with _storage_errors("read"), stream:
        yield stream
