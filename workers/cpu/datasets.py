"""Prepare YOLO training data from published mask and fish-box datasets."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from anemo_domain import store

from .media import Progress


def mask_pixel_box(mask, width, height):
    """Find a half-open pixel box directly in row-major RLE (including edge pixels)."""
    counts = mask["counts"]
    if mask["size"] != [height, width] or not counts:
        raise ValueError("Mask dimensions differ from the source frame.")
    xmin, ymin, xmax, ymax = width, height, 0, 0
    offset = 0
    for i, length in enumerate(counts):
        if type(length) is not int or length < 0:
            raise ValueError("Mask run lengths must be nonnegative integers.")
        if i % 2 and length:
            start_y, start_x = divmod(offset, width)
            end_y, end_x = divmod(offset + length - 1, width)
            # A run spanning two rows includes both the right and left edges.
            xmin = min(xmin, start_x if start_y == end_y else 0)
            xmax = max(xmax, end_x + 1 if start_y == end_y else width)
            ymin, ymax = min(ymin, start_y), max(ymax, end_y + 1)
        offset += length
    if offset != width * height:
        raise ValueError("Mask run lengths do not fill the source frame.")
    if ymin == height:
        return None
    return xmin, ymin, xmax, ymax


def _bounding_box(mask, width, height):
    box = mask_pixel_box(mask, width, height)
    if box is None:
        return None
    xmin, ymin, xmax, ymax = box
    return ((xmin + xmax) / (2 * width), (ymin + ymax) / (2 * height),
            (xmax - xmin) / width, (ymax - ymin) / height)


@dataclass
class _Frame:
    image: Path
    # A reviewed class can have no instances, making that frame a verified negative.
    classes: dict[str, list[tuple]] = field(default_factory=dict)


def _merge_labels(frame, index, labels, names):
    for cls, boxes in labels.items():
        boxes.sort()
        if cls in frame.classes and boxes != frame.classes[cls]:
            raise ValueError(f"Dataset versions disagree on frame {index}, class {names[cls]}. Select one revision.")
        frame.classes[cls] = boxes


def _fish_frames(source, records, names, fish_classes):
    media = Path(source["media"])
    manifest = json.loads((media / "manifest.json").read_text())
    width, height = manifest["width"], manifest["height"]
    classes = {c["id"]: c["name"] for c in source["classes"]}
    for entry in source["frames"]:
        index = entry["index"]
        if type(index) is not int or not 0 <= index < len(manifest["frames"]):
            raise ValueError("Fish box references a frame outside the source clip.")
        if not entry["boxes"]:
            raise ValueError("A fish dataset cannot infer a negative from an empty frame.")
        # Every retained fish detection in this frame has a final label. Include the
        # other fish builds' species so relabeling a track conflicts across versions.
        labels = {cls: [] for cls in fish_classes}
        for detection in entry["boxes"]:
            cls = detection["class_id"]
            if cls not in classes:
                raise ValueError("Fish box references a class outside the dataset.")
            x0, y0, x1, y1 = detection["xyxy"]
            if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
                raise ValueError(f"Invalid fish box on frame {index}.")
            labels[cls].append(((x0 + x1) / (2 * width), (y0 + y1) / (2 * height),
                                (x1 - x0) / width, (y1 - y0) / height))
        key = (source["source_hash"], index)
        image = media / "frames" / f"{index:06}.jpg"
        frame = records.setdefault(key, _Frame(image))
        _merge_labels(frame, index, labels, names)


def _reviewed_frames(source, records, names):
    annotation = source["annotation"]
    source_classes = {str(c["id"]): c["name"] for c in source["classes"]}
    names.update(source_classes)
    objects = {str(obj["id"]): str(obj["class_id"]) for obj in annotation["objects"]}
    media = Path(source["media"])
    manifest = json.loads((media / "manifest.json").read_text())
    count = len(manifest["frames"])
    coverage = defaultdict(set)
    for review in annotation["reviews"]:
        start, end = review["start"], review["end"]
        if not 0 <= start <= end < count:
            raise ValueError("Review range is outside the source clip.")
        reviewed = {str(c) for c in review["class_ids"]}
        if not reviewed <= source_classes.keys():
            raise ValueError("Review references an unknown project class.")
        for index in range(start, end + 1):
            coverage[index].update(reviewed)
    for index, reviewed in coverage.items():
        key = (source["source_hash"], index)
        image = media / "frames" / f"{index:06}.jpg"
        frame = records.setdefault(key, _Frame(image))
        if source.get("mask_dir") is None:
            masks = source["masks"].get(str(index), {})
        else:
            path = Path(source["mask_dir"]) / f"{index}.json"
            with path.open("rb") as mask_file:
                masks = json.load(mask_file)
        labels = {c: [] for c in reviewed}
        for obj, cls in objects.items():
            if cls not in reviewed:
                continue
            if obj not in masks:
                raise ValueError(f"Frame {index} is missing a mask for {obj}. Run propagation before publishing.")
            box = _bounding_box(masks[obj], manifest["width"], manifest["height"])
            if box is not None:
                labels[cls].append(box)
        _merge_labels(frame, index, labels, names)


def _positive_classes(frame_keys, frames):
    return {cls for key in frame_keys for cls, boxes in frames[key].classes.items() if boxes}


class DatasetSplitError(ValueError):
    """The labels are usable, but the selected sources need more footage to train."""


def _split(frames, classes):
    keys = sorted(frames)
    if len(keys) < 2:
        raise DatasetSplitError("At least two labeled frames are needed for a training and validation split.")
    groups = defaultdict(list)
    for key in keys:
        groups[key[0]].append(key)
    if len(groups) == 1:
        size = max(1, round(len(keys) * 0.2))
        # Slide the holdout if an end-only split would remove a class from training.
        positives = [{cls for cls, boxes in frames[key].classes.items() if boxes} for key in keys]
        outside = Counter(cls for positive in positives[:-size] for cls in positive)
        total = sum(len(positive) for positive in positives)
        best_stop = None
        for stop in range(len(keys), size - 1, -1):
            if all(outside[cls] for cls in classes):
                if best_stop is None:
                    best_stop = stop
                if outside.total() < total:
                    best_stop = stop
                    break
            if stop > size:
                outside.update(positives[stop - 1])
                outside.subtract(positives[stop - size - 1])
        validation = set(keys[best_stop - size:best_stop]) if best_stop is not None else set()
        strategy = "same-video contiguous holdout"
    else:
        validation = set()
        totals = Counter(cls for group in groups.values() for cls in _positive_classes(group, frames))
        target = max(1, round(len(groups) * 0.2))
        # Use complete independent clips while retaining at least one training example per class.
        remaining = sorted(groups.items(), key=lambda pair: (
            not _positive_classes(pair[1], frames), len(pair[1]), pair[0],
        ))
        held = 0
        for _, group in remaining:
            represented = _positive_classes(group, frames)
            if all(totals[cls] > 1 for cls in represented):
                validation.update(group)
                held += 1
                totals.subtract(represented)
                if held == target:
                    break
        strategy = "held-out source video"
    if not validation:
        raise DatasetSplitError("A validation split would remove a class from training. Add labeled footage of that class.")
    return keys, validation, strategy


def dataset_records(sources):
    """Resolve reviewed instances by source video and frame, including verified negatives."""
    if not sources:
        raise ValueError("Select at least one published dataset version.")
    fish_classes = {
        cls["id"]: cls["name"] for source in sources if source.get("format") == "fish-boxes-v1"
        for cls in source["classes"]
    }
    records, names = {}, dict(fish_classes)
    for source in sources:
        if source.get("format") == "fish-boxes-v1":
            _fish_frames(source, records, names, fish_classes)
        else:
            _reviewed_frames(source, records, names)
    return records, names


def _prepare_dataset(sources):
    records, names = dataset_records(sources)
    classes = _positive_classes(records, records)
    if not classes:
        raise ValueError("Selected datasets have no reviewed object instances.")
    for (_, index), frame in records.items():
        missing = classes - frame.classes.keys()
        if missing:
            labels = ", ".join(sorted(names[c] for c in missing))
            raise ValueError(f"Frame {index} needs review for {labels}. Review those classes and publish a new version.")
    keys, validation, strategy = _split(records, classes)
    return records, names, sorted(classes), keys, validation, strategy


def load_dataset_sources(snapshot_keys):
    """Resolve merged versions to their immutable source snapshots once per export."""
    sources = {}
    for snapshot_key in snapshot_keys:
        snapshot = store.read_json(snapshot_key)
        if snapshot.get("format") == "merged-v1":
            for key in snapshot["sources"]:
                if key not in sources:
                    sources[key] = store.read_json(key)
        else:
            sources[snapshot_key] = snapshot
    for src in sources.values():
        src["media"] = store.artifact(src["media"])
        if src.get("format") == "fish-boxes-v1":
            continue
        key = src["masks_key"]
        directory = store.artifact(key).parent / "masks" if key else None
        if directory and directory.is_dir():
            src["mask_dir"] = directory
        else:
            src["masks"] = store.read_json(key) if key else {}
    return sources


def validate_dataset(sources: list[dict]) -> int:
    """Check label coverage and the split, and count unique training and validation frames."""
    records, *_ = _prepare_dataset(sources)
    return len(records)


def export_dataset(sources: list[dict], out: Path, report: Progress) -> dict:
    report(0, "Reading dataset labels")
    records, names, ordered, keys, validation, strategy = _prepare_dataset(sources)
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
        try:
            os.link(frame.image, destination)
        except OSError:
            shutil.copyfile(frame.image, destination)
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
