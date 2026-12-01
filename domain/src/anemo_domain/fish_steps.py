"""Independent motion and detector passes for a guided dataset draft."""

import json
import logging
from collections import defaultdict

from anemo_domain import azure_storage, store as s
from anemo_domain.fish_sampling import sample_indices

from . import fish_builder as builder, fish_track_edits as edits


logger = logging.getLogger(__name__)


def saved_motion_runs(db, video_id, *, project_id=None, media_key=None, limit=None):
    return db.execute(
        """SELECT id, result_key FROM jobs
           WHERE video_id=%(video_id)s AND kind IN ('video_motion','fish_motion')
             AND status='completed' AND result_key IS NOT NULL
             AND (%(project_id)s::text IS NULL OR project_id=%(project_id)s)
             AND (%(media_key)s::text IS NULL OR params::jsonb->>'media'=%(media_key)s)
           ORDER BY created_at DESC NULLS LAST, id DESC LIMIT %(limit)s""",
        {"video_id": video_id, "project_id": project_id, "media_key": media_key, "limit": limit},
    )


def _reusable_motion(db, video):
    for run in saved_motion_runs(db, video["id"], project_id=video["project_id"], media_key=video["media_key"]):
        key = run["result_key"]
        try:
            timeline = s.read_json(f"{key}/timeline.json")
            ranks = s.read_json(f"{key}/intervals.json")
            if (timeline["stage"] != "complete" or timeline["frame_count"] != video["frame_count"]
                    or not isinstance(timeline["motion"]["points"], list) or not isinstance(ranks["intervals"], list)):
                raise ValueError("Incompatible motion artifact")
        except (FileNotFoundError, KeyError, TypeError, ValueError):
            logger.warning("Saved motion could not be reused project_id=%s video_id=%s job_id=%s",
                           video["project_id"], video["id"], run["id"])
            continue
        return key
    return None


def draft(db, video, name, settings):
    motion_key = _reusable_motion(db, video)
    bid = s.uid()
    key = f"inputs/{bid}/tracks.json"
    s.write_json(key, {"tracks": [], "sampled_frames": 0, "intervals": [], "processed_ranks": [],
                       "detection_runs": [], "interval_scope": "full"})
    settings.update(crop_review="review", motion_state="pending")
    message = "Choose whether to measure motion."
    if motion_key:
        settings.update(motion_state="completed", motion_key=motion_key, motion_reused=True)
        message = "Using saved motion analysis. Choose footage to search."
    db.execute("""INSERT INTO fish_builds(id,project_id,video_id,name,settings,status,tracks_key,message,created_at)
                  VALUES (%s,%s,%s,%s,%s,'crop_review',%s,%s,%s)""",
               (bid, video["project_id"], video["id"], name, json.dumps(settings), key, message, s.now()))
    return s.one(db, "fish_builds", bid)


def skip_if_pending(db, build):
    settings = json.loads(build["settings"])
    if settings.get("workflow") == "guided" and settings.get("motion_state") == "pending":
        settings["motion_state"] = "skipped"
        db.execute("UPDATE fish_builds SET settings=%s WHERE id=%s", (json.dumps(settings), build["id"]))


def intervals(build, geometry=None):
    settings = json.loads(build["settings"])
    if settings.get("workflow") == "guided":
        key = settings.get("motion_key")
        return s.read_json(f"{key}/intervals.json")["intervals"] if key else []
    if geometry is None:
        geometry = s.read_json(build["tracks_key"]) if build["tracks_key"] else {}
    raw = geometry.get("intervals", [])
    return [i for i in raw if i.get("score") is not None]


def interval_coverage(intervals, runs):
    spans = []
    for lo, end in sorted((r["start_frame"], r["end_frame"] + 1) for r in runs):
        if spans and lo <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([lo, end])
    for interval in intervals:
        first, stop = interval["start_frame"], interval["stop_frame"]
        interval["selected"] = any(lo <= first and end >= stop for lo, end in spans)
        interval["partial"] = not interval["selected"] and any(lo < stop and first < end for lo, end in spans)
    return intervals


def resolve_range(build, video, scope, rank=None, start_frame=None, end_frame=None):
    if scope == "full" and all(v is None for v in (rank, start_frame, end_frame)):
        return 0, video["frame_count"] - 1
    if scope == "ranked" and rank is not None and start_frame is None and end_frame is None:
        interval = next((i for i in intervals(build) if i["rank"] == rank), None)
        if not interval:
            raise s.Problem(422, "Choose a ranked interval from the motion analysis for this video.")
        return interval["start_frame"], interval["stop_frame"] - 1
    if (scope == "range" and rank is None and start_frame is not None and end_frame is not None
            and 0 <= start_frame <= end_frame < video["frame_count"]):
        return start_frame, end_frame
    raise s.Problem(422, "Choose the entire video, a motion interval, or a valid inclusive frame range.")


def idle(db, bid, revision):
    build = builder.require_review(db, bid, revision, "crop_review", "empty")
    if json.loads(build["settings"]).get("workflow") != "guided":
        raise s.Problem(409, "This build uses the automatic workflow.")
    return build


def motion(db, bid, revision, skip, *, user_id):
    build = idle(db, bid, revision)
    if skip:
        skip_if_pending(db, build)
        builder.enter(db, bid, "crop_review", "Choose footage for fish detection or add a track.")
        return
    video = s.one(db, "videos", build["video_id"])
    job = s.add_job(db, video["project_id"], "fish_motion",
                    {"media": video["media_key"], "build_id": bid, "settings": json.loads(build["settings"])},
                    video["id"], user_id=user_id)
    builder.enter(db, bid, "measuring_motion", "Measuring motion across the video.", job_id=job["id"])


def search(db, bid, revision, scope, rank=None, start_frame=None, end_frame=None, model_id=s.MEGAFISH_ID,
           *, user_id, **overrides):
    build = idle(db, bid, revision)
    video = s.one(db, "videos", build["video_id"])
    first, last = resolve_range(build, video, scope, rank, start_frame, end_frame)
    settings = json.loads(build["settings"])
    model = s.detector_record(db, video["project_id"], model_id)
    checkpoint = model["checkpoint"]
    if checkpoint and not azure_storage.connection_string() and not s.artifact(checkpoint).is_file():
        raise s.Problem(422, "The selected detector checkpoint is missing from this workspace.")
    skip_if_pending(db, build)
    run = {"scope": scope, "rank": rank, "start_frame": first, "end_frame": last,
           "model_id": model_id, "model_name": model["name"],
           "sample_fps": settings.get("sample_fps"), "detector_confidence": settings["detector_confidence"], **overrides}
    job = s.add_job(db, video["project_id"], "fish_search",
                    {"media": video["media_key"], "build_id": bid, "settings": run, "checkpoint": checkpoint},
                    video["id"], model_id, user_id=user_id)
    builder.enter(db, bid, "detecting", "Searching the selected footage for fish.", job_id=job["id"])


def after_motion(db, build, key):
    settings = json.loads(build["settings"])
    settings.pop("motion_reused", None)
    settings.update(motion_state="completed", motion_key=key)
    db.execute("UPDATE fish_builds SET settings=%s WHERE id=%s", (json.dumps(settings), build["id"]))
    builder.enter(db, build["id"], "crop_review", "Motion analysis complete. Choose footage to search.")


def overlap(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    if not intersection:
        return 0.0
    union = (a[2]-a[0])*(a[3]-a[1]) + (b[2]-b[0])*(b[3]-b[1]) - intersection
    return intersection / union


def repeated_observations(existing, fresh):
    before = defaultdict(list)
    for track in existing:
        for obs in track["observations"]:
            before[obs["frame"]].append(obs["box"])
    matches = defaultdict(list)
    for track in fresh:
        for obs in track["observations"]:
            frame = obs["frame"]
            for slot, box in enumerate(before[frame]):
                iou = overlap(obs["box"], box)
                if iou >= 0.8:
                    matches[frame].append((iou, track["id"], slot))
    duplicates = set()
    for frame, options in matches.items():
        assigned = set()
        for _, tid, slot in sorted(options, reverse=True):
            if slot not in assigned and (tid, frame) not in duplicates:
                assigned.add(slot)
                duplicates.add((tid, frame))
    return duplicates


def after_search(db, build, params, key):
    raw = s.read_json(f"{key}/tracks.json")
    data = builder.review_geometry(build, db)
    duplicates = repeated_observations(data["tracks"], raw["tracks"])
    manifest = s.read_json(f"{params['media']}/manifest.json")
    excluded = edits.excluded_frames(data, json.loads(build["decisions"]))
    added = 0
    observations = 0
    for track in raw["tracks"]:
        fresh = [o for o in track["observations"] if (track["id"], o["frame"]) not in duplicates]
        if not fresh:
            continue
        tid = edits.allocate_track_id(data)
        ranked = {c["frame"]: c for c in track["candidates"]}
        new = {"id": tid, "observations": [], "candidates": [], "selected": []}
        for o in fresh:
            obs = {**o, "source_track_id": tid, "model_id": params["settings"].get("model_id", s.MEGAFISH_ID)}
            crop = edits.fallback_crop(obs, tid, manifest)
            if old := ranked.get(o["frame"]):
                crop.update({field: old[field] for field in ("quality", "partial", "crop_box") if field in old})
                if old["id"] in track["selected"]:
                    new["selected"].append(crop["id"])
            new["observations"].append(obs)
            new["candidates"].append(crop)
        new["selected"] = edits.select_views(new, excluded)
        data["tracks"].append(new)
        added += 1
        observations += len(fresh)
    data["detection_runs"].append({**params["settings"], "job_id": build["job_id"], "result_key": key,
                                   "sampled_frames": raw["sampled_frames"], "new_tracks": added,
                                   "new_observations": observations, "repeated_observations": len(duplicates)})
    edits.store_geometry(db, build, data)
    builder.enter(db, build["id"], "crop_review",
                  f"Search complete. Added {added} new track{'s' if added != 1 else ''}.")


def searched_indices(runs, frames):
    scanned = set()
    for run in runs:
        first = run["start_frame"]
        interval = {"start_frame": first, "stop_frame": run["end_frame"] + 1, "start": frames[first]["time"]}
        scanned.update(sample_indices(interval, frames, run["sample_fps"]))
    return scanned
