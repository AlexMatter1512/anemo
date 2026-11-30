"""Read and publish artifacts in the configured private Azure Blob container."""

import json
import logging
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import chain
from pathlib import Path
from typing import BinaryIO

from azure.core.exceptions import (
    AzureError,
    ClientAuthenticationError,
    HttpResponseError,
    ResourceExistsError,
    ResourceNotFoundError,
)
from azure.storage.blob import BlobServiceClient, ContainerClient, ContentSettings


def connection_string() -> str | None:
    return os.environ.get("AZURE_STORAGE_CONNECTION_STRING")


def compute_connection(role: str, step: str) -> str | None:
    if (role, step) in {
        ("cpu", "import"), ("cpu", "export"), ("cpu", "fish_motion"),
        ("ml", "analysis"), ("ml", "track"), ("ml", "train"), ("ml", "fish_sam"),
        ("ml", "fish_detect"), ("ml", "fish_search"), ("ml", "fish_identify"), ("ml", "fish_identify_track"),
    }:
        return connection_string()
    return None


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
    except ResourceExistsError:
        raise FileExistsError("The Azure artifact already exists.") from None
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


def _service(connection: str) -> BlobServiceClient:
    try:
        return BlobServiceClient.from_connection_string(connection, http_logging_level=logging.DEBUG)
    except ValueError:
        raise ValueError("Invalid Azure Blob Storage configuration.") from None


@contextmanager
def artifact_container(*, connection: str) -> Iterator[ContainerClient]:
    with _storage_errors("open"), _service(connection) as service:
        yield service.get_container_client(_container_name())


def read_bytes(key: str, *, container: ContainerClient) -> bytes:
    _validate_key(key)
    with _storage_errors("read"):
        return container.download_blob(key, max_concurrency=1).readall()


def download_file(key: str, destination: Path, *, container: ContainerClient) -> None:
    _validate_key(key)
    with _storage_errors("read"):
        transfer = container.download_blob(key, max_concurrency=1)
        with destination.open("wb") as stream:
            transfer.readinto(stream)


def _upload(
    container: ContainerClient, key: str, data: bytes | BinaryIO, content_type: str, *, overwrite: bool = False,
) -> None:
    container.upload_blob(
        key, data, overwrite=overwrite, max_concurrency=1, content_settings=ContentSettings(content_type=content_type),
    )


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8")


def read_json(key: str, *, connection: str):
    _validate_key(key)
    with _storage_errors("read"), _service(connection) as service:
        content = service.get_blob_client(_container_name(), key).download_blob().readall()
    return json.loads(content)


def write_json(key: str, value: object, *, connection: str, overwrite: bool = False) -> None:
    _validate_key(key)
    data = _json_bytes(value)
    with _storage_errors("write"), _service(connection) as service:
        _upload(service.get_container_client(_container_name()), key, data, "application/json", overwrite=overwrite)


def upload_attempt(
    out: Path, key: str, summary: dict, files: Iterable[tuple[str, str]], *, connection: str,
) -> None:
    """Publish the selected attempt files and write its summary as the completion marker."""
    _validate_key(key)
    summary_data = _json_bytes(summary)
    root = out.resolve()
    with _storage_errors("upload"), _service(connection) as service:
        container = service.get_container_client(_container_name())
        for name, content_type in files:
            _validate_key(name)
            path = (root / name).resolve()
            if name == "summary.json" or not path.is_relative_to(root):
                raise ValueError("Invalid attempt artifact path.")
            with path.open("rb") as source:
                _upload(container, f"{key}/{name}", source, content_type)
        _upload(container, f"{key}/summary.json", summary_data, "application/json")


def upload_import(out: Path, key: str, summary: dict, *, connection: str) -> None:
    files = chain(
        (("preview.mp4", "video/mp4"), ("manifest.json", "application/json")),
        ((f"frames/{index:06d}.jpg", "image/jpeg") for index in range(summary["frame_count"])),
    )
    upload_attempt(out, key, summary, files, connection=connection)


def upload_analysis(out: Path, key: str, summary: dict, *, connection: str) -> None:
    upload_attempt(out, key, summary, (("results.json", "application/json"),), connection=connection)


def upload_motion(out: Path, key: str, summary: dict, *, connection: str) -> None:
    files = (("timeline.json", "application/json"), ("intervals.json", "application/json"))
    upload_attempt(out, key, summary, files, connection=connection)


def upload_fish_tracks(out: Path, key: str, summary: dict, *, connection: str) -> None:
    files = chain(
        (("timeline.json", "application/json"), ("tracks.json", "application/json")),
        ((f"thumbnails/{image.name}", "image/jpeg") for image in sorted((out / "thumbnails").glob("*.jpg"))),
    )
    upload_attempt(out, key, summary, files, connection=connection)


def upload_dataset_export(out: Path, key: str, summary: dict, *, connection: str) -> None:
    paths = json.loads((out / "files.json").read_text())
    files = chain(
        ((name, "image/jpeg" if name.endswith(".jpg") else "application/octet-stream") for name in paths),
        (("files.json", "application/json"),),
    )
    upload_attempt(out, key, summary, files, connection=connection)


def upload_training(out: Path, key: str, summary: dict, *, connection: str) -> None:
    upload_attempt(out, key, summary, (("best.pt", "application/octet-stream"),), connection=connection)


def upload_species(out: Path, key: str, summary: dict, *, connection: str) -> None:
    upload_attempt(out, key, summary, (("species.json", "application/json"),), connection=connection)


def _mask_files(out: Path, summary: dict) -> Iterable[tuple[str, str]]:
    masks = sorted((out / "masks").glob("[0-9]*.json"))
    if len(masks) != summary["frame_count"]:
        raise ValueError("Tracking results do not contain the expected frame masks.")
    return chain(
        (("masks.json", "application/json"),),
        ((f"masks/{path.name}", "application/json") for path in masks),
    )


def upload_track(out: Path, key: str, summary: dict, *, connection: str) -> None:
    upload_attempt(out, key, summary, _mask_files(out, summary), connection=connection)


def upload_fish_sam(out: Path, key: str, summary: dict, *, connection: str) -> None:
    files = chain(_mask_files(out, summary), (("boxes.json", "application/json"),))
    upload_attempt(out, key, summary, files, connection=connection)
