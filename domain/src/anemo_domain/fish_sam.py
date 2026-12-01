"""Queue SAM work and incorporate its geometry into a fish dataset build."""

import json
import logging
from pathlib import PurePosixPath

from . import fish_builder as builder, fish_steps, fish_track_edits as edits, store as s

logger = logging.getLogger(__name__)


def _review_source(db, build_id, revision):
    build = builder.require_review(db, build_id, revision, "crop_review", "empty")
    video = s.one(db, "videos", build["video_id"])
    if not build["tracks_key"] or video["status"] != "ready" or not video["media_key"] or not video["frame_count"]:
        raise s.Problem(409, "Finish video preparation before adding a track.")
    return build, video


def _source_version(build, video):
    return build["tracks_key"], video["id"], video["media_key"], video["frame_count"]


def start(build_id, revision, mode, frame, prompts, scope="full", rank=None, start_frame=None, end_frame=None,
          *, user_id):
    with s.database() as db:
        build, video = _review_source(db, build_id, revision)
    first, last = fish_steps.resolve_range(build, video, scope, rank, start_frame, end_frame)
    if not first <= frame <= last or any(not first <= prompt["frame"] <= last for prompt in prompts):
        raise s.Problem(422, "Choose the preview frame and place all prompts inside the tracking range.")
    if not any(prompt["positive"] for prompt in prompts):
        raise s.Problem(422, "Add an Include point on the fish.")

    key = f"inputs/{s.uid()}/fish-sam.json"
    document = {"objects": [{"id": "fish"}], "prompts": [{**prompt, "object_id": "fish"} for prompt in prompts]}
    s.write_json(key, document)
    params = {
        "build_id": build_id, "revision": revision, "mode": mode, "frame": frame, "media": video["media_key"],
        "document": key, "scope": scope, "rank": rank, "start_frame": first, "end_frame": last,
    }
    with s.database(write=True) as db:
        current, current_video = _review_source(db, build_id, revision)
        if _source_version(current, current_video) != _source_version(build, video):
            raise s.Problem(409, "The video or its tracks changed. Reload the build before tracking.")
        job = s.add_job(db, current["project_id"], "fish_sam", params, current_video["id"], user_id=user_id)
    logger.info("Fish SAM queued user_id=%s build_id=%s job_id=%s revision=%s mode=%s",
                user_id, build_id, job["id"], revision, mode)
    return job


def completed_result(db, build_id, job_id):
    job = s.one(db, "jobs", job_id)
    if job["kind"] != "fish_sam":
        raise s.Problem(404, "This build has no such SAM result.")
    params = json.loads(job["params"])
    if params.get("build_id") != build_id:
        raise s.Problem(404, "This build has no such SAM result.")
    if job["status"] != "completed" or not job["result_key"]:
        raise s.Problem(409, "Wait for SAM to finish processing this track.")
    return params, job["result_key"]


def frame_result(build_id, job_id, index):
    with s.database() as db:
        params, key = completed_result(db, build_id, job_id)
    summary = s.read_json(f"{key}/summary.json")
    if (params["mode"] == "preview" and index != params["frame"]
            or params["mode"] == "propagate" and not (
                params.get("start_frame", 0) <= index <= params.get("end_frame", summary["frame_count"] - 1)
            )):
        raise s.Problem(404, "This SAM result has no mask for the requested frame.")
    mask = s.read_json(f"{key}/masks/{index}.json").get("fish")
    return {"mask": mask if mask and any(mask["counts"][1::2]) else None,
            "observed_frames": summary["observed_frames"]}


def add(build_id, job_id, revision, species):
    with s.database() as db:
        build, video = _review_source(db, build_id, revision)
        params, key = completed_result(db, build_id, job_id)
    if params["mode"] != "propagate":
        raise s.Problem(422, "Track the fish through the selected range before adding it.")

    data = s.read_json(build["tracks_key"])
    sources = data.setdefault("sam_sources", {})
    if job_id in sources:
        raise s.Problem(409, "This SAM result was already added to the build.")
    if params["revision"] != revision or params["media"] != video["media_key"]:
        raise s.Problem(409, "The build changed while tracking. Track the fish again before adding it.")
    boxes = s.read_json(f"{key}/boxes.json")
    if not boxes:
        raise s.Problem(422, "SAM found no fish masks. Update the points and track again.")
    edits.prepare(data, video)
    sources[job_id] = {"result_key": key, "document": params["document"], "frame": params["frame"],
                       **{field: params[field] for field in ("scope", "rank", "start_frame", "end_frame") if field in params}}
    track_id = edits.allocate_track_id(data)
    source = f"sam-{job_id}"
    manifest = s.read_json(f"{video['media_key']}/manifest.json")
    observations = [{**box, "source_track_id": source, "geometry_source": "sam", "score": None} for box in boxes]
    crops = [edits.fallback_crop(observation, source, manifest) for observation in observations]
    decisions = json.loads(build["decisions"])
    excluded = edits.excluded_frames(data, decisions)
    eligible = [crop for crop in crops if crop["frame"] not in excluded]
    selected = []
    if eligible:
        # Keep the seed view and sample both ends of the visible track for species identification.
        seed = min(eligible, key=lambda crop: abs(crop["frame"] - params["frame"]))
        selected = list(dict.fromkeys(crop["id"] for crop in (seed, eligible[len(eligible) // 4], eligible[3 * len(eligible) // 4])))
    data["tracks"].append({"id": track_id, "observations": observations, "candidates": crops, "selected": selected})

    if build["status"] == "empty":
        decisions = {tid: decision for tid, decision in decisions.items() if decision.get("source") == "human"}
    selections = json.loads(build["selections"])
    crop_sources = json.loads(build["crop_sources"])
    if species:
        decisions[track_id] = {"decision": "accepted", "source": "human", "species": species,
                               "kept_frames": [observation["frame"] for observation in observations]}
        selections[track_id] = []
        crop_sources[track_id] = "human"

    original = data.setdefault("detection_tracks_key", build["tracks_key"])
    merged_key = str(PurePosixPath(original).with_name(f"review-{s.uid()}.json"))
    s.write_json(merged_key, data)
    with s.database(write=True) as db:
        current, current_video = _review_source(db, build_id, revision)
        _, current_key = completed_result(db, build_id, job_id)
        if _source_version(current, current_video) != _source_version(build, video) or current_key != key:
            raise s.Problem(409, "The video or its tracks changed. Reload the build before adding this result.")
        db.execute(
            "UPDATE fish_builds SET tracks_key=%s, decisions=%s, selections=%s, crop_sources=%s, species_key=NULL WHERE id=%s",
            (merged_key, json.dumps(decisions), json.dumps(selections), json.dumps(crop_sources), build_id),
        )
        fish_steps.skip_if_pending(db, current)
        builder.enter(db, build_id, "crop_review", "Edit tracks and choose crops for identification.")
        updated = s.one(db, "fish_builds", build_id)
    logger.info("Fish SAM track added build_id=%s job_id=%s track_id=%s revision=%s", build_id, job_id, track_id, updated["revision"])
    return updated
