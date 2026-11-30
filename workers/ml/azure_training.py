"""Stage one completed Azure dataset export for the native training process."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from anemo_domain import azure_storage
from cpu.media import Progress

from .assets import builtin_checkpoint
from .training import train_detector


_DATASET_FILES = {"data.yaml", "manifest.json"}
_SPLITS = {"train", "val"}
_EXTENSIONS = {"images": ".jpg", "labels": ".txt"}


def _indexed_files(value: object) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        raise ValueError("The dataset export has an invalid file index.")
    if len(set(value)) != len(value) or not _DATASET_FILES.issubset(value):
        raise ValueError("The dataset export file index has missing or repeated files.")
    for name in value:
        if name in _DATASET_FILES:
            continue
        parts = name.split("/")
        if len(parts) != 3 or any(part in ("", ".", "..") for part in parts) or any(c in name for c in "\\\x00:"):
            raise ValueError("The dataset export contains an invalid relative file path.")
        directory, split, filename = parts
        extension = _EXTENSIONS.get(directory)
        if not extension or split not in _SPLITS or not filename.endswith(extension):
            raise ValueError("The dataset export file index contains an unexpected file.")
    return value


def _validate_dataset_config(dataset: Path) -> None:
    config = json.loads((dataset / "data.yaml").read_text(encoding="utf-8"))
    if (
        not isinstance(config, dict) or set(config) != {"train", "val", "names"}
        or config["train"] != "images/train" or config["val"] != "images/val"
        or not isinstance(config["names"], list) or not all(isinstance(name, str) for name in config["names"])
    ):
        raise ValueError("The exported dataset configuration must use the exported training and validation images.")


def train_azure(
    previous: str, checkpoint: str, epochs: int, out: Path, report: Progress, *, connection: str,
) -> dict:
    """Materialize the exact exported files, then keep the trained checkpoint in the attempt output."""
    out.mkdir(parents=True, exist_ok=True)
    report(0, "Downloading the exported dataset")
    with TemporaryDirectory(prefix="training-input-", dir=out) as scratch:
        inputs = Path(scratch)
        dataset = inputs / "dataset"
        weights = inputs / "checkpoint.pt"
        with azure_storage.artifact_container(connection=connection) as container:
            index = azure_storage.read_bytes(f"{previous}/files.json", container=container)
            for name in _indexed_files(json.loads(index)):
                path = dataset / name
                path.parent.mkdir(parents=True, exist_ok=True)
                azure_storage.download_file(f"{previous}/{name}", path, container=container)
            _validate_dataset_config(dataset)
            try:
                azure_storage.download_file(checkpoint, weights, container=container)
            except FileNotFoundError:
                cached = builtin_checkpoint(checkpoint)
                if cached is None:
                    raise
                weights = cached
        return train_detector(dataset, str(weights), epochs, out, report)
