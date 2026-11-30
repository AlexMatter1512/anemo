"""Run YOLO and MegaFish detection on the indexed project frames."""

from __future__ import annotations

import json
import math
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

from cpu.media import Progress, read_indexed_frame

BUILTIN_CHECKPOINTS = {"yolo26n.pt", "yolo26s.pt"}


def _device() -> str:
    import torch

    requested = os.getenv("STUDIO_DEVICE", "auto").strip().lower()
    if requested not in {"", "auto"}:
        device = torch.device(requested)
        if device.type == "cpu":
            return "cpu"
        if device.type == "mps":
            return "mps" if torch.backends.mps.is_available() else "cpu"
        if device.type == "cuda":
            index = device.index or 0
            return f"cuda:{index}" if index < torch.cuda.device_count() else "cpu"
        raise ValueError("STUDIO_DEVICE must be auto, cpu, mps, or cuda[:index].")
    if torch.cuda.is_available():
        return "cuda:0"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _load_model(checkpoint: str):
    from ultralytics import YOLO

    if checkpoint not in BUILTIN_CHECKPOINTS and not Path(checkpoint).is_file():
        raise ValueError("Selected detector checkpoint is missing.")
    return YOLO(checkpoint, task="detect")


def _detections(result) -> list[dict]:
    boxes = result.boxes
    if boxes is None or len(boxes) == 0:
        return []
    coords = boxes.xyxyn.tolist()
    classes = boxes.cls.tolist()
    scores = boxes.conf.tolist()
    return [
        {"xyxy": [max(0.0, min(1.0, n)) for n in rect], "class_id": int(cls),
         "label": result.names[int(cls)], "confidence": float(score)}
        for rect, cls, score in zip(coords, classes, scores, strict=True)
    ]


def predict_indexed_frames(model, checkpoint, media, frames, confidence, used_devices, report, *, input_size=None):
    """Yield raw Ultralytics results on indexed frames, falling back to CPU on accelerator errors."""
    return _predict_frames(
        model, checkpoint, frames, lambda index: str(media / "frames" / f"{index:06d}.jpg"),
        confidence, used_devices, report, input_size=input_size,
    )


def _predict_frames(model, checkpoint, frames, load_input, confidence, used_devices, report, *, input_size=None):
    device = _device()
    size = {} if input_size is None else {"imgsz": input_size}
    for offset in range(0, len(frames), 4):
        batch = frames[offset:offset + 4]
        images = [load_input(frame["index"]) for frame in batch]
        try:
            results = model.predict(images, conf=confidence, device=device, verbose=False, **size)
        except (RuntimeError, NotImplementedError) as exc:
            if device == "cpu" or not any(s in str(exc).lower() for s in ("mps", "metal", "cuda", "out of memory")):
                raise
            device = "cpu"
            report(offset / len(frames), "Continuing inference on CPU")
            model = _load_model(checkpoint)
            results = model.predict(images, conf=confidence, device=device, verbose=False, **size)
        used_devices.add(device)
        for _, result in zip(batch, results, strict=True):
            yield result
        done = offset + len(batch)
        report(done / len(frames), f"Analyzed {done} of {len(frames)} frames")


def _class_maps(source_names):
    """Keep the selected detector's IDs and append new labels in ancestry order."""
    names, ids_by_name, mappings = {}, {}, []
    for source, labels in enumerate(source_names):
        mapping = {}
        for local_id, name in sorted(labels.items()):
            canonical = name.strip().casefold()
            if canonical not in ids_by_name:
                global_id = local_id if source == 0 else max(names, default=-1) + 1
                names[global_id] = name
                ids_by_name[canonical] = global_id
            mapping[local_id] = ids_by_name[canonical]
        mappings.append(mapping)
    return names, mappings


def _iou(a, b):
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    intersection = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union


def _merge_detections(frame_results, names, mappings):
    """Match equal-label boxes across models. Different labels can overlap on a physical object."""
    candidates = []
    for source, boxes in enumerate(frame_results):
        for box in boxes:
            class_id = mappings[source][box["class_id"]]
            candidates.append((source, {**box, "class_id": class_id, "label": names[class_id]}))
    candidates.sort(key=lambda pair: pair[1]["confidence"], reverse=True)
    by_class = {}
    kept = []
    for source, box in candidates:
        matches = by_class.setdefault(box["class_id"], [])
        # One detection per contributing model in a match preserves separate
        # instances in crowded scenes. Stable ties favor the selected detector.
        eligible = ((_iou(box["xyxy"], coords), sources) for coords, sources in matches if source not in sources)
        overlap, sources = max(eligible, key=lambda match: match[0], default=(0, None))
        if overlap >= .5:
            sources.add(source)
        else:
            matches.append((box["xyxy"], {source}))
            kept.append(box)
    return kept


def _megafish_predictions(read_frame, frames, confidence, report):
    """Convert the specialized detector's pixel boxes into the video player's normalized boxes."""
    from .fish_detector import FishDetector

    detector = FishDetector()
    for done, item in enumerate(frames, 1):
        frame = read_frame(item["index"])
        height, width = frame.shape[:2]
        boxes, scores = detector.predict(frame, confidence)
        yield [
            {"xyxy": [float(x0 / width), float(y0 / height), float(x1 / width), float(y1 / height)],
             "class_id": 0, "label": "fish", "confidence": float(score)}
            for (x0, y0, x1, y1), score in zip(boxes, scores, strict=True)
        ]
        report(done / len(frames), f"Analyzed {done} of {len(frames)} frames")


def analyze_video(media: Path, checkpoint: str | None, confidence: float, out: Path, report: Progress,
                  *, ancestor_checkpoints: list[str] | None = None) -> dict:
    """Predict with YOLO checkpoints, or with pinned MegaFish ONNX weights when checkpoint is None."""
    return analyze_indexed_frames(
        lambda: json.loads((media / "manifest.json").read_text(encoding="utf-8"))["frames"],
        lambda index: read_indexed_frame(media, index),
        checkpoint, confidence, out, report, ancestor_checkpoints=ancestor_checkpoints,
        load_yolo_input=lambda index: str(media / "frames" / f"{index:06d}.jpg"),
    )


def analyze_indexed_frames(load_frames, read_frame, checkpoint: str | None, confidence: float,
                           out: Path, report: Progress, *, ancestor_checkpoints: list[str] | None = None,
                           load_yolo_input=None) -> dict:
    """Run detection on indexed frames loaded from disk or decoded from object storage."""
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("Confidence must be between zero and one.")
    frames = load_frames()
    if not frames:
        raise ValueError("The selected video contains no prepared frames.")
    checkpoints = list(dict.fromkeys([checkpoint, *(ancestor_checkpoints or [])]))
    combined = len(checkpoints) > 1
    out.mkdir(parents=True, exist_ok=True)
    partial = out / "results.json.part"
    max_objects = max_classes = 0
    used_devices = set()
    with ExitStack() as files:
        streams, source_names = [], []
        for source, path in enumerate(checkpoints):
            def stage_progress(fraction, message, source=source):
                if combined:
                    report(.95 * (source + fraction) / len(checkpoints),
                           f"Detector {source + 1} of {len(checkpoints)} · {message}")
                else:
                    report(fraction, message)

            stage_progress(0, "Loading detector")
            if path is None:
                source_names.append({0: "fish"})
                used_devices.add("cpu")
                predictions = _megafish_predictions(read_frame, frames, confidence, stage_progress)
            else:
                model = _load_model(path)
                source_names.append(dict(model.names))
                predictions = map(_detections, _predict_frames(
                    model, path, frames, load_yolo_input or read_frame, confidence, used_devices, stage_progress))
                del model
            if combined:
                # Process one checkpoint at a time. GPU memory and RAM usage stay
                # bounded as users repeatedly fine-tune earlier project models.
                spool = files.enter_context(tempfile.TemporaryFile(mode="w+", encoding="utf-8", dir=out))
                for boxes in predictions:
                    spool.write(json.dumps(boxes, separators=(",", ":")) + "\n")
                spool.seek(0)
                streams.append(map(json.loads, spool))
            else:
                streams.append(predictions)
        names, mappings = _class_maps(source_names) if combined else (source_names[0], [])
        with partial.open("w", encoding="utf-8") as writer:
            writer.write("[")
            for i, (frame, *frame_results) in enumerate(zip(frames, *streams, strict=True)):
                boxes = _merge_detections(frame_results, names, mappings) if combined else frame_results[0]
                total, distinct = len(boxes), len({box["class_id"] for box in boxes})
                max_objects, max_classes = max(max_objects, total), max(max_classes, distinct)
                if i:
                    writer.write(",")
                json.dump({"index": frame["index"], "time": frame["time"], "total": total,
                           "distinct": distinct, "boxes": boxes}, writer, separators=(",", ":"))
                if combined and (i + 1) % 32 == 0:
                    report(.95 + .05 * (i + 1) / len(frames), "Combining detector results")
            writer.write("]")
    partial.replace(out / "results.json")
    report(1, "Analysis complete")
    return {"frame_count": len(frames), "max_objects": max_objects, "max_classes": max_classes,
            "device": ",".join(sorted(used_devices)), "class_names": names}
