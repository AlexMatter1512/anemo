"""Detect fish tracks and identify species from selected crops."""

import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image

from cpu.indexed_media import IndexedMedia, as_indexed_media
from cpu.media import Progress
from cpu.motion import _CHART_LIMIT, MotionTimelineWriter, load_timeline, measure_intervals
from anemo_domain.fish_identification import MODEL_ID
from anemo_domain.fish_sampling import sample_indices

from .detection import _device, _load_model, _predict_frames, predict_indexed_frames
from .fish_crops import FishCropTracker
from .fish_detector import FishDetector, INPUT_SIZE

BIOCLIP = "hf-hub:imageomics/bioclip-2"
IDENTIFICATION_MODELS = {MODEL_ID: BIOCLIP}


def _save(out, filename, result):
    out.mkdir(parents=True, exist_ok=True)
    (out / filename).write_text(json.dumps(result, allow_nan=False))
    return result


def _record_sample(timeline, frame, timestamp, detections, peak_score, bucket_width):
    sample = {
        "frame": frame, "time": timestamp, "count": len(detections), "peak_score": peak_score,
        "boxes": [{"track_id": str(d["track_id"]), "box": d["box"], "score": d["score"],
                   **({"detector_label": d["detector_label"]} if "detector_label" in d else {})}
                  for d in detections[:100]],
    }
    if peak_score is not None and (timeline["peak_score"] is None or peak_score > timeline["peak_score"]):
        timeline.update(peak_score=peak_score, peak_frame=frame)
    plotted = timeline["samples"]
    if timeline["sampled_frames"] % bucket_width == 0:
        plotted.append(sample)
    elif (sample["count"], peak_score or 0) > (plotted[-1]["count"], plotted[-1]["peak_score"] or 0):
        # Keep the most informative sample in each bucket while retaining exact aggregate counts.
        plotted[-1] = sample
    timeline["sampled_frames"] += 1
    timeline["detection_count"] += len(detections)


def _search_samples(media, indices, detector, checkpoint, confidence, report):
    if checkpoint is None:
        read_frame = as_indexed_media(media).read_frame
        for index in indices:
            frame = read_frame(index)
            boxes, scores = detector.predict(frame, confidence=confidence)
            yield index, frame, boxes, scores, None, detector.peak_score
        return
    frames = [{"index": index} for index in indices]
    if isinstance(media, Path):
        results = predict_indexed_frames(
            detector, checkpoint, media, frames, confidence, set(), report, input_size=INPUT_SIZE,
        )
    else:
        results = _predict_frames(
            detector, checkpoint, frames, media.read_frame, confidence, set(), report, input_size=INPUT_SIZE,
        )
    for item, result in zip(frames, results, strict=True):
        boxes = result.boxes
        if boxes is None:
            yield item["index"], result.orig_img, [], [], [], None
            continue
        scores = boxes.conf.tolist()
        labels = [result.names[int(i)] for i in boxes.cls.tolist()]
        yield item["index"], result.orig_img, boxes.xyxy.tolist(), scores, labels, max(scores, default=None)


def detect_tracks(media: Path | IndexedMedia, out: Path, settings: dict, report: Progress) -> dict:
    frames, timeline = load_timeline(media, settings)
    scope = timeline["interval_scope"]
    confidence = timeline["detector"]["confidence"]
    fps = timeline["detector"]["sample_fps"]
    writer = MotionTimelineWriter(out, timeline)
    if settings.get("analysis_step") == "search":
        timeline["motion"] = None
        intervals = []
        first, last = settings["start_frame"], settings["end_frame"]
        selected = [{"start": frames[first]["time"], "start_frame": first, "stop_frame": last + 1}]
        start_progress = 0
    else:
        start_progress = 0.45
        intervals = measure_intervals(
            media, frames, timeline, writer, lambda progress, message: report(start_progress * progress, message)
        )
        if scope == "full":
            selected = [{"start": frames[0]["time"], "start_frame": 0, "stop_frame": len(frames)}]
        else:
            selected = intervals[:1] if scope == "top" else sorted(intervals, key=lambda i: i["start_frame"])
    for interval in intervals:
        interval["selected"] = scope != "top" or interval["rank"] == 1
    count = sum(1 for interval in selected for _ in sample_indices(interval, frames, fps))
    timeline.update(stage="detection", sample_total=count, intervals=intervals[:_CHART_LIMIT],
                    interval_count=len(intervals))
    writer.publish()
    tracks = []
    seen_tracks = set()
    if count:
        report(start_progress, f"Loading {timeline['detector']['name']}")
        checkpoint = settings.get("checkpoint")
        detector = _load_model(checkpoint) if checkpoint else FishDetector()
        bucket_width = math.ceil(count / _CHART_LIMIT)
        for interval in selected:
            tracker = FishCropTracker(first_id=len(tracks) + 1)
            indices = sample_indices(interval, frames, fps)
            for index, frame, boxes, scores, labels, peak in _search_samples(
                    media, indices, detector, checkpoint, confidence, report):
                timestamp = frames[index]["time"]
                detections = tracker.update(frame, index, timestamp, boxes, scores, labels)
                seen_tracks.update(d["track_id"] for d in detections)
                _record_sample(timeline, index, timestamp, detections, peak, bucket_width)
                timeline["track_count"] = len(seen_tracks)
                if writer.due():
                    writer.publish()
                sampled = timeline["sampled_frames"]
                report(start_progress + (1 - start_progress) * sampled / count,
                       f"Detecting fish · {sampled} of {count} frames")
            for track in tracker.tracks():
                tracks.append(track)
                chosen_ids = set(track["selected"])
                timeline["chosen_count"] += len(chosen_ids)
                for crop in track["candidates"]:
                    if crop["id"] in chosen_ids and len(timeline["chosen"]) < _CHART_LIMIT:
                        timeline["chosen"].append({
                            "track_id": track["id"], "crop_id": crop["id"],
                            **{k: crop[k] for k in ("frame", "time", "box", "crop_box", "score")},
                        })
    timeline["stage"] = "complete"
    writer.publish()
    return _save(out, "tracks.json", {
        "detector": timeline["detector"]["model_id"], "interval_scope": scope,
        "intervals": intervals, "processed_ranks": [i["rank"] for i in intervals if i["selected"]],
        "tracks": tracks, "sampled_frames": timeline["sampled_frames"],
    })


def _open_image(media: Path | IndexedMedia, index: int) -> Image.Image:
    if isinstance(media, Path):
        return Image.open(media / "frames" / f"{index:06d}.jpg")
    return Image.fromarray(media.read_frame(index)[..., ::-1])


def make_thumbnails(media: Path | IndexedMedia, folder: Path, detections: list[dict], *, thumbnail_path) -> None:
    """Render crop previews from the indexed frame and the stored crop rectangle."""
    (folder / "thumbnails").mkdir(exist_ok=True)
    views = defaultdict(list)
    for track in detections:
        for crop in track["candidates"]:
            views[crop["frame"]].append((track["id"], crop))
    for index, crops in views.items():
        with _open_image(media, index) as image:
            for track_id, crop in crops:
                view = image.crop(crop["crop_box"])
                view.thumbnail((480, 320))
                view.save(thumbnail_path(folder, track_id, crop["id"]), "JPEG", quality=86)


def _fish_taxa(classifier, candidates):
    fish_classes = {"Actinopterygii", "Elasmobranchii", "Holocephali", "Petromyzonti",
                    "Myxini", "Coelacanthi", "Dipneusti", "Chondrichthyes"}
    # In this TreeOfLife release most bony fish have an order and a blank class.
    other_orders = {"", "Copelata", "Squamata", "Testudines"}
    allowed = None if candidates is None else {
        " ".join(name.split()).casefold(): name.strip() for name in candidates if name.strip()
    }
    indices, names, common = [], [], {}
    for i, (lineage, common_name) in enumerate(classifier.get_current_txt_names()):
        _, phylum, klass, order, _, genus, epithet = lineage
        is_fish = klass in fish_classes or (not klass and order not in other_orders)
        if phylum != "Chordata" or not genus or not epithet or not is_fish:
            continue
        species = f"{genus} {epithet}"
        if allowed is not None and species.casefold() not in allowed:
            continue
        indices.append(i)
        names.append(species)
        if common_name:
            common.setdefault(species, common_name)
    if allowed:
        matched = {name.casefold() for name in names}
        missing = [name for key, name in allowed.items() if key not in matched]
        if missing:
            raise ValueError(
                f"BioCLIP could not find {', '.join(missing)} in its fish taxonomy. "
                "Start a new build with corrected scientific names or leave the candidate list blank."
            )
    if not indices:
        raise ValueError("BioCLIP has no matching fish species.")
    unique, inverse = np.unique(names, return_inverse=True)
    return indices, unique, inverse, common


def _score_track(classifier, media, track, embeddings, names, inverse, common):
    candidates = {c["id"]: c for c in track["candidates"]}
    keys = track["selected"]
    if not keys or len(set(keys)) != len(keys) or any(k not in candidates for k in keys):
        raise ValueError(f"Track {track['id']} needs a valid selection of fish crops.")
    images = []
    for key in keys:
        crop = candidates[key]
        with _open_image(media, crop["frame"]) as frame:
            images.append(frame.crop(crop["crop_box"]).convert("RGB"))
    predictions = classifier.create_probabilities_for_images(images, keys, embeddings)
    per_crop = np.stack([np.bincount(inverse, weights=predictions[k].numpy(), minlength=len(names))
                         for k in keys])
    mean = per_crop.mean(axis=0)
    leaders = np.argsort(-mean, kind="stable")[:3]
    winners = per_crop.argmax(axis=1)
    return {
        "id": track["id"],
        "top": [{"species": str(names[i]), "common_name": common.get(names[i], ""), "score": float(mean[i])}
                for i in leaders],
        "per_crop": [{"id": k, "species": str(names[i])} for k, i in zip(keys, winners, strict=True)],
        "agree": int(np.count_nonzero(winners == leaders[0])),
    }


def _classify(media, tracks, settings, model, device, report):
    import torch
    from bioclip import TreeOfLifeClassifier

    report(0, f"Loading BioCLIP 2 and fish taxonomy on {device}")
    classifier = TreeOfLifeClassifier(model_str=model, device=device)
    indices, names, inverse, common = _fish_taxa(classifier, settings.get("species_candidates"))
    embeddings = classifier.get_txt_embeddings()
    embeddings = embeddings.index_select(1, torch.tensor(indices, dtype=torch.long, device=embeddings.device))
    predictions = []
    with torch.inference_mode(), torch.compiler.set_stance("force_eager"):
        for i, track in enumerate(tracks, 1):
            predictions.append(_score_track(classifier, media, track, embeddings, names, inverse, common))
            report(i / len(tracks), f"Identified {i} of {len(tracks)} tracks")
    return {"model": model, "device": device, "candidate_count": len(names), "tracks": predictions}


def identify_tracks(media: Path | IndexedMedia, tracks: list[dict], out: Path, settings: dict, report: Progress) -> dict:
    model = IDENTIFICATION_MODELS[settings.get("identification_model_id", MODEL_ID)]
    if not tracks:
        return _save(out, "species.json", {"model": model, "candidate_count": 0, "tracks": []})
    device = _device()
    try:
        result = _classify(media, tracks, settings, model, device, report)
    except (RuntimeError, NotImplementedError) as exc:
        if device == "cpu" or not any(k in str(exc).lower() for k in ("mps", "metal", "cuda", "out of memory")):
            raise
    else:
        return _save(out, "species.json", result)
    # Exit the handler first so the failed accelerator model can release its memory.
    result = _classify(media, tracks, settings, model, "cpu", report)
    return _save(out, "species.json", result)
