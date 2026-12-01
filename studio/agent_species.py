"""Resolve the selected track crops and render them from indexed video frames."""

import json
from base64 import b64encode
from io import BytesIO

from anemo_domain import fish_builder, fish_track_edits, store
from PIL import Image

import azure_storage
from agent_tools import MAX_IMAGE_BYTES, _read_artifact


def resolve(db, project_id: str, selection: dict) -> dict:
    build = store.one(db, "fish_builds", selection["build_id"])
    if build["project_id"] != project_id:
        raise store.Problem(404, "This dataset build does not belong to this chat’s project.")
    if build["revision"] != selection["revision"] or build["status"] not in ("crop_review", "species_review"):
        raise store.Problem(409, "This build has changed. Reload it before selecting crops.")
    video = store.one(db, "videos", build["video_id"])
    if video["project_id"] != project_id or video["status"] != "ready" or not video["media_key"]:
        raise store.Problem(409, "The video evidence is unavailable in this project.")

    data = fish_builder.review_geometry(build, db)
    track = next((item for item in data["tracks"] if item["id"] == selection["track_id"]), None)
    if track is None:
        raise store.Problem(422, "Choose a track from this dataset build.")
    excluded = fish_track_edits.excluded_frames(data, json.loads(build["decisions"]))
    candidates = {crop["id"]: crop for crop in track["candidates"] if crop["frame"] not in excluded}
    ids = selection["crop_ids"]
    if len(set(ids)) != len(ids) or not set(ids) <= candidates.keys():
        raise store.Problem(422, "Choose distinct retained crops from this track.")
    return {
        "selection": selection,
        "media_key": video["media_key"],
        "frame_count": video["frame_count"],
        "crops": [{key: candidates[id][key] for key in ("frame", "crop_box")} for id in ids],
    }


def crop_jpeg(video: dict, crop: dict) -> bytes:
    frame = crop["frame"]
    if not isinstance(frame, int) or not 0 <= frame < video["frame_count"]:
        raise store.Problem(422, "A selected crop is outside this video.")
    try:
        raw = _read_artifact(f"{video['media_key']}/frames/{frame:06d}.jpg", MAX_IMAGE_BYTES)
        with Image.open(BytesIO(raw), formats=["JPEG"]) as image, BytesIO() as output:
            left, top, right, bottom = crop["crop_box"]
            if not (image.width * image.height <= 32_000_000 and 0 <= left < right <= image.width
                    and 0 <= top < bottom <= image.height):
                raise store.Problem(422, "A selected crop has invalid image bounds.")
            region = image.crop((left, top, right, bottom)).convert("RGB")
            region.thumbnail((960, 960))
            region.save(output, "JPEG", quality=83)
            return output.getvalue()
    except FileNotFoundError:
        raise store.ArtifactMissing("The selected crop frame does not exist.") from None
    except Image.DecompressionBombError:
        raise store.Problem(422, "The selected crop frame is too large.") from None
    except (azure_storage.StorageError, OSError, ValueError):
        raise store.ArtifactUnavailable("Could not read the selected crop from storage.") from None


def image_part(video: dict, crop: dict) -> dict:
    data = b64encode(crop_jpeg(video, crop)).decode("ascii")
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + data}}
