"""Serve the indexed image regions used during fish track review."""

import json
from functools import lru_cache
from io import BytesIO

from anemo_domain import fish_builder, fish_track_edits, store
from fastapi import APIRouter, Response
from PIL import Image

import azure_storage

router = APIRouter()


def _build_video(build_id):
    with store.database() as db:
        build = store.one(db, "fish_builds", build_id)
        video = store.one(db, "videos", build["video_id"])
    return build, video


def _render(media, index, box, *, pad=False):
    try:
        data = azure_storage.read_blob(f"{media}/frames/{index:06d}.jpg")
        with Image.open(BytesIO(data)) as frame, BytesIO() as output:
            rectangle = fish_track_edits.padded_box(box, *frame.size) if pad else box
            image = frame.crop(rectangle).convert("RGB")
            image.thumbnail((480, 320))
            image.save(output, format="JPEG")
            contents = output.getvalue()
    except FileNotFoundError:
        raise store.ArtifactMissing("The indexed frame does not exist.") from None
    except (azure_storage.StorageError, OSError, ValueError):
        raise store.ArtifactUnavailable("Could not read the crop from storage.") from None
    return Response(contents, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.get("/api/fish-builds/{build_id}/crops/{track_id}/{crop_id}.jpg")
def candidate_crop(build_id: str, track_id: str, crop_id: str):
    build, video = _build_video(build_id)
    crop = next((
        candidate for track in fish_builder.tracks(build) for candidate in track["candidates"]
        if candidate.get("source_track_id", track["id"]) == track_id and candidate["id"] == crop_id
    ), None)
    if crop is None:
        raise store.Problem(404, "This crop is not a candidate in this build.")
    return _render(video["media_key"], crop["frame"], crop["crop_box"])


@router.get("/api/fish-builds/{build_id}/tracks/{track_id}/frames")
def track_frames(build_id: str, track_id: str):
    build, video = _build_video(build_id)
    if not build["tracks_key"]:
        raise store.Problem(404, "This build has no observed tracks.")
    data = store.read_json(build["tracks_key"])
    fish_track_edits.prepare(data, video)
    track = next((entry for entry in data["tracks"] if entry["id"] == track_id), None)
    if track is None:
        raise store.Problem(404, "This track does not belong to the build.")
    excluded = fish_track_edits.excluded_frames(data, json.loads(build["decisions"]))
    return {"frames": fish_track_edits.frame_views(build_id, track, excluded)}


@router.get("/api/fish-builds/{build_id}/tracks/{track_id}/frames/{index}.jpg")
def observation_crop(build_id: str, track_id: str, index: int):
    build, video = _build_video(build_id)
    track = fish_builder.find_track(build, track_id)
    observation = next((obs for obs in track["observations"] if obs["frame"] == index), None)
    if observation is None:
        raise store.Problem(404, "This track has no observation on that frame.")
    return _render(video["media_key"], index, observation["box"])


@lru_cache(maxsize=8)
def _source_boxes(key):
    return {(obs.get("source_track_id", track["id"]), obs["frame"]): obs["box"]
            for track in store.read_json(key)["tracks"] for obs in track["observations"]}


@router.get("/api/fish-builds/{build_id}/source-tracks/{track_id}/frames/{index}.jpg")
def source_crop(build_id: str, track_id: str, index: int):
    build, video = _build_video(build_id)
    box = _source_boxes(build["tracks_key"]).get((track_id, index)) if build["tracks_key"] else None
    if box is None:
        raise store.Problem(404, "This source track has no observation on that frame.")
    return _render(video["media_key"], index, box, pad=True)
