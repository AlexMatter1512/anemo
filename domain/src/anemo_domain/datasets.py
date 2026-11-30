"""Resolve reviewed video datasets without loading images or model libraries."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

Artifact = str | Path
JsonReader = Callable[[Artifact], dict]


def _artifact_member(base: Artifact, member: str) -> Artifact:
    if isinstance(base, Path):
        return base / member
    return f"{base}/{member}"


def _read_local_json(key: Artifact) -> dict:
    return json.loads(Path(key).read_bytes())


def _read_frame_masks(source, index: int, read_json: JsonReader, legacy_masks: dict) -> dict:
    directory = source.get("mask_dir")
    if directory is not None:
        return read_json(_artifact_member(directory, f"{index}.json"))
    if "masks" in source:
        return source["masks"].get(str(index), {})
    key = source.get("masks_key")
    if not key:
        return {}
    if key not in legacy_masks:
        parent = key.parent if isinstance(key, Path) else PurePosixPath(key).parent
        sidecar = parent / "masks" / f"{index}.json"
        try:
            return read_json(sidecar if isinstance(key, Path) else sidecar.as_posix())
        except FileNotFoundError:
            legacy_masks[key] = read_json(key)
    return legacy_masks[key].get(str(index), {})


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
class Frame:
    media: Artifact
    index: int
    # A reviewed class can have no instances, making that frame a verified negative.
    classes: dict[str, list[tuple]] = field(default_factory=dict)

    @property
    def image(self) -> Artifact:
        return _artifact_member(self.media, f"frames/{self.index:06}.jpg")


def _merge_labels(frame, index, labels, names):
    for cls, boxes in labels.items():
        boxes.sort()
        if cls in frame.classes and boxes != frame.classes[cls]:
            raise ValueError(f"Dataset versions disagree on frame {index}, class {names[cls]}. Select one revision.")
        frame.classes[cls] = boxes


def _fish_frames(source, records, names, fish_classes, manifest):
    media = source["media"]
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
        frame = records.setdefault(key, Frame(media, index))
        _merge_labels(frame, index, labels, names)


def _reviewed_frames(source, records, names, manifest, read_masks):
    annotation = source["annotation"]
    source_classes = {str(c["id"]): c["name"] for c in source["classes"]}
    names.update(source_classes)
    objects = {str(obj["id"]): str(obj["class_id"]) for obj in annotation["objects"]}
    media = source["media"]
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
        frame = records.setdefault(key, Frame(media, index))
        reviewed_objects = {obj: cls for obj, cls in objects.items() if cls in reviewed}
        masks = read_masks(source, index) if reviewed_objects else {}
        labels = {c: [] for c in reviewed}
        for obj, cls in reviewed_objects.items():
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


def dataset_records(sources, *, read_json: JsonReader = _read_local_json):
    """Resolve reviewed instances by source video and frame, including verified negatives."""
    sources = list(sources)
    if not sources:
        raise ValueError("Select at least one published dataset version.")
    fish_classes = {
        cls["id"]: cls["name"] for source in sources if source.get("format") == "fish-boxes-v1"
        for cls in source["classes"]
    }
    records, names = {}, dict(fish_classes)
    manifests = {}
    legacy_masks = {}
    for source in sources:
        media = source["media"]
        if media not in manifests:
            manifests[media] = read_json(_artifact_member(media, "manifest.json"))
        if source.get("format") == "fish-boxes-v1":
            _fish_frames(source, records, names, fish_classes, manifests[media])
        else:
            _reviewed_frames(
                source, records, names, manifests[media],
                lambda item, index: _read_frame_masks(item, index, read_json, legacy_masks),
            )
    return records, names


def prepare_dataset(sources, *, read_json: JsonReader = _read_local_json):
    records, names = dataset_records(sources, read_json=read_json)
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


def validate_dataset(sources, *, read_json: JsonReader = _read_local_json) -> int:
    """Check label coverage and the split, and count unique training and validation frames."""
    records, *_ = prepare_dataset(sources, read_json=read_json)
    return len(records)


def load_dataset_sources(snapshot_keys: Iterable[str], *, read_json: JsonReader) -> dict[str, dict]:
    """Resolve immutable merged snapshots to ordered, deduplicated leaf versions."""
    sources = {}
    expanded = set()
    visiting = set()

    def visit(key):
        if key in visiting:
            raise ValueError("Dataset snapshot has a cycle in its merge history.")
        if key in expanded:
            return
        snapshot = read_json(key)
        if snapshot.get("format") == "merged-v1":
            visiting.add(key)
            for leaf in snapshot["sources"]:
                visit(leaf)
            visiting.remove(key)
        else:
            sources[key] = snapshot
        expanded.add(key)

    for key in snapshot_keys:
        visit(key)
    return sources
