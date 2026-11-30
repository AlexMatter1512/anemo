"""Write YOLO training files from frozen annotation and fish-box datasets."""

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import shutil

from anemo_domain import azure_storage, datasets, store
from anemo_domain.datasets import (
    Artifact,
    DatasetSplitError as DatasetSplitError,
    JsonReader,
    _bounding_box as _bounding_box,
    dataset_records as dataset_records,
    mask_pixel_box as mask_pixel_box,
    prepare_dataset,
    validate_dataset as validate_dataset,
)

from .media import Progress


def load_dataset_sources(snapshot_keys):
    """Map the reference local snapshot keys to Path-backed sources."""
    snapshots = datasets.load_dataset_sources(snapshot_keys, read_json=store.read_json)
    for source in snapshots.values():
        source["media"] = store.artifact(source["media"])
        if source.get("format") == "fish-boxes-v1":
            continue
        key = source["masks_key"]
        directory = store.artifact(key).parent / "masks" if key else None
        if directory and directory.is_dir():
            source["mask_dir"] = directory
        else:
            source["masks"] = store.read_json(key) if key else {}
    return snapshots


def _link_frame(source: Artifact, destination: Path) -> None:
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)


def export_dataset(
    sources: list[dict], out: Path, report: Progress, *,
    read_json: JsonReader | None = None,
    copy_frame: Callable[[Artifact, Path], None] = _link_frame,
) -> dict:
    report(0, "Reading dataset labels")
    options = {"read_json": read_json} if read_json is not None else {}
    records, names, ordered, keys, validation, strategy = prepare_dataset(sources, **options)
    class_index = {cls: i for i, cls in enumerate(ordered)}
    for split in ("train", "val"):
        for directory in ("images", "labels"):
            (out / directory / split).mkdir(parents=True, exist_ok=True)

    for done, key in enumerate(keys, 1):
        frame = records[key]
        split = "val" if key in validation else "train"
        digest = hashlib.sha256(key[0].encode()).hexdigest()
        stem = f"{digest}_{key[1]:06}"
        destination = out / "images" / split / (stem + ".jpg")
        copy_frame(frame.image, destination)
        rows = [
            str(class_index[cls]) + " " + " ".join(f"{coordinate:.9f}" for coordinate in box)
            for cls in ordered for box in frame.classes[cls]
        ]
        (out / "labels" / split / (stem + ".txt")).write_text("".join(line + "\n" for line in rows))
        report(done / len(keys), f"Exported {done} of {len(keys)} frames")

    frozen_names = [names[cls] for cls in ordered]
    # JSON is a YAML subset and safely quotes user-defined class names. Relative
    # image directories keep the dataset portable between the local and cloud workers.
    (out / "data.yaml").write_text(json.dumps({"train": "images/train", "val": "images/val", "names": frozen_names}))
    summary = {"names": frozen_names, "class_ids": ordered, "datasets": [s["id"] for s in sources],
               "train_frames": len(keys) - len(validation), "val_frames": len(validation), "validation": strategy}
    (out / "manifest.json").write_text(json.dumps(summary))
    return summary


def export_azure_dataset(snapshot_keys: list[str], out: Path, report: Progress, *, connection: str) -> dict:
    """Fetch metadata first and download only frames accepted by dataset validation."""
    with azure_storage.artifact_container(connection=connection) as container:
        def read_json(key: Artifact) -> dict:
            return json.loads(azure_storage.read_bytes(str(key), container=container))

        def copy_frame(source: Artifact, destination: Path) -> None:
            azure_storage.download_file(str(source), destination, container=container)

        sources = datasets.load_dataset_sources(snapshot_keys, read_json=read_json)
        summary = export_dataset(list(sources.values()), out, report, read_json=read_json, copy_frame=copy_frame)

    # The next worker can fetch exact paths with Blob read permission, without listing the container.
    files = ["data.yaml", "manifest.json"]
    for directory, extension in (("images", ".jpg"), ("labels", ".txt")):
        files.extend(sorted(path.relative_to(out).as_posix() for path in (out / directory).glob(f"*/*{extension}")))
    (out / "files.json").write_text(json.dumps(files))
    return summary
