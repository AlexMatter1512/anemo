"""Read live detection diagnostics or reconstruct the evidence retained by older builds."""

import json
from collections import defaultdict

from anemo_domain import fish_steps, fish_track_edits as edits, store as s
from anemo_domain.fish_sampling import sample_indices


def _legacy_analysis(result, media_key, settings):
    manifest = s.read_json(f"{media_key}/manifest.json")
    frames = manifest["frames"]
    scope = result.get("interval_scope", settings.get("interval_scope", "full"))
    ranked = result.get("intervals", [])
    ranks = set(result.get("processed_ranks", []))
    processed = sorted((i for i in ranked if i["rank"] in ranks), key=lambda i: i["start_frame"])
    # The original detector always used five frames per second. Compare the replayed
    # schedule to its saved count before presenting any reconstructed negative samples.
    schedule = [index for interval in processed for index in sample_indices(interval, frames)]
    observations = defaultdict(list)
    chosen = []
    tracks = result["tracks"]
    for track in tracks:
        for obs in track["observations"]:
            observations[obs["frame"]].append({"track_id": track["id"], "box": obs["box"], "score": obs["score"]})
        for crop in track["candidates"]:
            if crop["id"] in track["selected"]:
                chosen.append({"track_id": track["id"], "crop_id": crop["id"],
                               **{k: crop[k] for k in ("frame", "time", "box", "crop_box", "score")}})

    complete = len(schedule) == result["sampled_frames"] and observations.keys() <= set(schedule)
    if not complete:
        schedule = sorted(observations)
    if len(schedule) > 1200:
        schedule = [schedule[round(i * (len(schedule) - 1) / 1199)] for i in range(1200)]
    samples = []
    for index in schedule:
        boxes = observations.get(index, [])
        samples.append({"frame": index, "time": frames[index]["time"], "count": len(boxes),
                        "peak_score": None, "boxes": boxes})
    return {
        "version": 1, "stage": "complete", "interval_scope": scope, "duration": manifest["duration"],
        "frame_count": len(frames), "motion": None,
        # Older whole-video runs stored one synthetic search range, without any motion measurement.
        "intervals": [
            {**interval, "selected": interval["rank"] in ranks, "peak_frame": None, "peak_time": None}
            for interval in ranked if scope != "full"
        ],
        "detector": {"name": "FathomNet MegaFishDetector (YOLOv5s)", "confidence": 0.2,
                     "sample_fps": 5, "input_size": 640},
        "sample_total": result["sampled_frames"], "sampled_frames": result["sampled_frames"],
        "detection_count": sum(len(boxes) for boxes in observations.values()), "track_count": len(tracks),
        "interval_count": len(ranked) if scope != "full" else 0, "chosen_count": len(chosen),
        "peak_score": None, "peak_frame": None,
        "sampling_reconstructed": complete, "samples": samples, "chosen": chosen,
    }


def _optional_json(key):
    try:
        return s.read_json(key)
    except FileNotFoundError:
        return None


def _live_timeline(job):
    if job["status"] not in ("queued", "running"):
        return None
    base = f"jobs/{job['id']}/{job['generation']}"
    progress = _optional_json(f"{base}/progress.json")
    prefix = f"{base}/{job['kind']}-"
    key = progress.get("attempt_key") if progress else None
    if not isinstance(key, str) or not key.startswith(prefix) or "/" in key[len(prefix):]:
        return None
    return _optional_json(f"{key}/live-timeline.json")


def _indexed_boxes(data):
    detected, added = defaultdict(list), defaultdict(list)
    for track in data.get("tracks", []):
        for obs in track["observations"]:
            origin = obs.get("geometry_source", "detector")
            dest = added if origin == "sam" else detected
            dest[obs["frame"]].append({"track_id": obs.get("source_track_id", track["id"]),
                                       "dataset_track_id": track["id"], "box": obs["box"],
                                       "score": obs["score"], "geometry_source": origin,
                                       **{k: obs[k] for k in ("detector_label", "model_id") if k in obs}})
    return detected, added


def exact_frame(build, video, index):
    if not 0 <= index < video["frame_count"]:
        raise s.Problem(404, "This video has no such frame.")
    frames = s.read_json(f"{video['media_key']}/manifest.json")["frames"]
    data = s.read_json(build["tracks_key"]) if build["tracks_key"] else {"tracks": []}
    settings = json.loads(build["settings"])
    detected, added = _indexed_boxes(data)
    if settings.get("workflow") == "guided":
        sampled = index in fish_steps.searched_indices(data.get("detection_runs", []), frames)
    elif build["tracks_key"]:
        original = s.read_json(data["detection_tracks_key"]) if data.get("detection_tracks_key") else data
        scope = original.get("interval_scope", settings.get("interval_scope", "full"))
        ranges = ([{"start_frame": 0, "stop_frame": len(frames), "start": frames[0]["time"]}]
                  if scope == "full" else [i for i in original.get("intervals", [])
                                            if i["rank"] in original.get("processed_ranks", [])])
        sampled = bool(detected[index]) or any(index in sample_indices(r, frames, settings.get("sample_fps", 5))
                                                for r in ranges if r["start_frame"] <= index < r["stop_frame"])
    else:
        sampled = False
    scores = [b["score"] for b in detected[index] if b["score"] is not None]
    return {"frame": index, "time": frames[index]["time"], "count": len(detected[index]),
            "boxes": detected[index], "added_boxes": added[index], "peak_score": max(scores, default=None),
            "sampled": sampled, "excluded": index in edits.excluded_frames(data, json.loads(build["decisions"]))}


def _guided(build, video, job, data, settings):
    manifest = s.read_json(f"{video['media_key']}/manifest.json")
    frames = manifest["frames"]
    runs = data.get("detection_runs", [])
    scanned = fish_steps.searched_indices(runs, frames)
    detected, added = _indexed_boxes(data)
    excluded = edits.excluded_frames(data, json.loads(build["decisions"]))
    motion_key = settings.get("motion_key")
    motion = s.read_json(f"{motion_key}/timeline.json")["motion"] if motion_key else None
    intervals = fish_steps.interval_coverage(fish_steps.intervals(build, data), runs)
    peaks = {}
    overall = None
    for run in runs:
        raw = _optional_json(f"{run['result_key']}/timeline.json")
        if raw:
            if raw.get("peak_score") is not None and (overall is None or raw["peak_score"] > overall[0]):
                overall = (raw["peak_score"], raw["peak_frame"])
            for sample in raw["samples"]:
                if sample["peak_score"] is not None:
                    index = sample["frame"]
                    peaks[index] = max(peaks.get(index, 0), sample["peak_score"])
    plotted = []
    width = max(1, (len(scanned) + 1199) // 1200)
    for position, index in enumerate(sorted(scanned)):
        boxes = detected.get(index, [])
        peak = peaks.get(index, max((b["score"] for b in boxes if b["score"] is not None), default=None))
        sample = {"frame": index, "time": frames[index]["time"], "count": len(boxes), "boxes": boxes[:100],
                  "peak_score": peak, "excluded": index in excluded}
        if position % width == 0:
            plotted.append(sample)
        elif (sample["count"], peak or 0) > (plotted[-1]["count"], plotted[-1]["peak_score"] or 0):
            plotted[-1] = sample
    selections = json.loads(build["selections"])
    chosen = []
    for t in data.get("tracks", []):
        selected = set(selections.get(t["id"], t["selected"]))
        chosen.extend({"track_id": t["id"], "crop_id": c["id"],
                       **{k: c[k] for k in ("frame", "time", "box", "crop_box", "score")}}
                      for c in t["candidates"] if c["id"] in selected and c["frame"] not in excluded)
    active = job and job["status"] in ("queued", "running") and job["kind"] in ("fish_motion", "fish_search")
    latest = runs[-1] if runs else settings
    if active and job["kind"] == "fish_search":
        latest = json.loads(job["params"])["settings"]
    analysis = {
        "version": 1, "stage": "complete", "interval_scope": "full", "duration": manifest["duration"],
        "frame_count": len(frames), "motion": motion, "intervals": intervals[:1200], "interval_count": len(intervals),
        "detector": {"name": latest.get("model_name", s.MEGAFISH_NAME),
                     "model_id": latest.get("model_id", s.MEGAFISH_ID), "input_size": 640,
                     "confidence": latest["detector_confidence"], "sample_fps": latest["sample_fps"]},
        "sample_total": len(scanned), "sampled_frames": len(scanned), "samples": plotted,
        "detection_count": sum(len(boxes) for boxes in detected.values()),
        "track_count": len({b["track_id"] for boxes in detected.values() for b in boxes}),
        "chosen_count": len(chosen), "chosen": chosen[:1200], "peak_score": overall[0] if overall else None,
        "peak_frame": overall[1] if overall else None,
        "added_frames": [{"frame": i, "time": frames[i]["time"], "boxes": b} for i, b in sorted(added.items())],
    }
    if active:
        live = _live_timeline(job)
        analysis["stage"] = "motion" if job["kind"] == "fish_motion" else "detection"
        if live:
            if job["kind"] == "fish_motion":
                analysis["motion"] = live["motion"]
            else:
                # Live track IDs are local to the in-progress pass. Committed passes use durable IDs.
                for field in ("sample_total", "sampled_frames", "samples", "peak_frame", "peak_score",
                              "detection_count", "track_count"):
                    analysis[field] = live[field]
    return {"build_id": build["id"], "availability": "recorded", "analysis": analysis}


def load(build, video, job):
    availability = "pending"
    analysis = None
    published = build["tracks_key"]
    reviewed = s.read_json(published) if published else {}
    settings = json.loads(build["settings"])
    if settings.get("workflow") == "guided":
        return _guided(build, video, job, reviewed, settings)
    original = reviewed.get("detection_tracks_key")
    if published:
        prefix = (original or published).rsplit("/", 1)[0]
        analysis = _optional_json(f"{prefix}/timeline.json")
        availability = "recorded"
        if analysis is None:
            analysis = _legacy_analysis(s.read_json(original) if original else reviewed,
                                        video["media_key"], settings)
            availability = "legacy"
    elif job and job["kind"] == "fish_detect" and json.loads(job["params"])["build_id"] == build["id"]:
        analysis = _live_timeline(job)
        if analysis is not None:
            availability = "recorded"
    if original and analysis:
        assignments = {(obs.get("source_track_id", track["id"]), obs["frame"]): track["id"]
                       for track in reviewed["tracks"] for obs in track["observations"]}
        excluded = set(reviewed.get("excluded_frames", []))
        for sample in analysis["samples"]:
            index = sample["frame"]
            sample["excluded"] = index in excluded
            for box in sample["boxes"]:
                box["dataset_track_id"] = assignments.get((box["track_id"], index), box["track_id"])
        added = defaultdict(list)
        for track in reviewed["tracks"]:
            for obs in track["observations"]:
                if obs.get("geometry_source") == "sam":
                    added[obs["frame"]].append({"track_id": obs["source_track_id"], "dataset_track_id": track["id"],
                                                "box": obs["box"], "score": None})
        if added:
            indexed = s.read_json(f"{video['media_key']}/manifest.json")["frames"]
            analysis["added_frames"] = [{"frame": index, "time": indexed[index]["time"], "boxes": boxes}
                                        for index, boxes in sorted(added.items())]
    return {"build_id": build["id"], "availability": availability, "analysis": analysis}
