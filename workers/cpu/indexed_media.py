"""Read an imported video's manifest and one indexed frame at a time."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from anemo_domain import azure_storage, store

from .media import read_indexed_frame

if TYPE_CHECKING:
    from azure.storage.blob import ContainerClient
    from cv2.typing import MatLike


class IndexedMedia(Protocol):
    def read_manifest(self) -> dict: ...
    def read_frame(self, index: int) -> MatLike: ...
    def stage_frame(self, index: int, destination: Path) -> None: ...


@dataclass(frozen=True, slots=True)
class _LocalIndexedMedia:
    folder: Path

    def read_manifest(self) -> dict:
        return json.loads((self.folder / "manifest.json").read_text(encoding="utf-8"))

    def read_frame(self, index: int) -> MatLike:
        return read_indexed_frame(self.folder, index)

    def stage_frame(self, index: int, destination: Path) -> None:
        destination.symlink_to((self.folder / "frames" / f"{index:06d}.jpg").resolve())


@dataclass(frozen=True, slots=True)
class _AzureIndexedMedia:
    key: str
    container: ContainerClient

    def read_manifest(self) -> dict:
        return json.loads(azure_storage.read_bytes(f"{self.key}/manifest.json", container=self.container))

    def read_frame(self, index: int) -> MatLike:
        import cv2
        import numpy as np

        data = azure_storage.read_bytes(self._frame_key(index), container=self.container)
        pixels = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR) if data else None
        if pixels is None:
            raise ValueError(f"Could not decode indexed frame {index}.")
        return pixels

    def stage_frame(self, index: int, destination: Path) -> None:
        azure_storage.download_file(self._frame_key(index), destination, container=self.container)

    def _frame_key(self, index: int) -> str:
        return f"{self.key}/frames/{index:06d}.jpg"


def as_indexed_media(media: Path | IndexedMedia) -> IndexedMedia:
    return _LocalIndexedMedia(media) if isinstance(media, Path) else media


@contextmanager
def open_indexed_media(key: str) -> Iterator[IndexedMedia]:
    connection = azure_storage.connection_string()
    if connection:
        with azure_storage.artifact_container(connection=connection) as container:
            yield _AzureIndexedMedia(key, container)
    else:
        yield _LocalIndexedMedia(store.artifact(key))
