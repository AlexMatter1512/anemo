"""Read-only, project-scoped video evidence for the Studio agent."""

import json
import logging
import math
from base64 import b64encode
from io import BytesIO
from typing import Annotated
from urllib.parse import urlencode

from anemo_domain.azure_storage import connection_string
from anemo_domain.store import Problem, artifact, database
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError

import azure_storage
import project_repository
import video_motion

logger = logging.getLogger(__name__)
MAX_IMAGES = 12
VIDEO_PAGE_SIZE = 25
MAX_INDEX_BYTES = 16 * 1024 * 1024
MAX_IMAGE_BYTES = 8 * 1024 * 1024


class ToolArguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class VideoList(ToolArguments):
    offset: Annotated[int, Field(ge=0, le=1_000_000)] = 0


class VideoArgument(ToolArguments):
    video_id: Annotated[str, Field(min_length=1, max_length=80)]


class Motion(VideoArgument):
    limit: Annotated[int, Field(ge=1, le=8)] = 5


class ExactFrame(VideoArgument):
    frame: Annotated[int, Field(ge=0)]


class FrameRange(VideoArgument):
    start_frame: Annotated[int, Field(ge=0)]
    end_frame: Annotated[int, Field(ge=0)]
    samples: Annotated[int, Field(ge=2, le=5)] = 5


SPECS = {
    "list_videos": (VideoList, "List videos in the current project, including preparation status, duration, and "
                                "has_motion_analysis. total_videos and videos_with_motion_analysis count the entire "
                                "project, including completed motion analyses with zero detected intervals. "
                                "Use next_offset only when you need more video names or IDs."),
    "motion_intervals": (Motion, "Read the highest-ranked saved motion intervals in a video. "
                                 "Motion can guide inspection but cannot identify a species."),
    "inspect_frame": (ExactFrame, "See the JPEG and exact presentation timestamp at one zero-based frame index."),
    "inspect_frame_range": (FrameRange, "See evenly spaced JPEG samples from an inclusive frame range. "
                                        "Samples do not cover every frame."),
}


def tool_definitions() -> list[dict]:
    definitions = []
    for name, (arguments, description) in SPECS.items():
        schema = arguments.model_json_schema()
        properties = {
            key: {field: value for field, value in prop.items() if field != "title"}
            for key, prop in schema["properties"].items()
        }
        definitions.append({
            "type": "function",
            "function": {
                "name": name, "description": description,
                "parameters": {"type": "object", "properties": properties, "required": schema.get("required", [])},
            },
        })
    return definitions


TOOLS = tool_definitions()


def _read_artifact(key: str, limit: int) -> bytes:
    if connection_string():
        with azure_storage.open_blob(key) as blob:
            if blob.size > limit:
                raise Problem(422, "This stored artifact is too large to inspect.")
            return b"".join(blob.download(length=blob.size))
    with artifact(key).open("rb") as file:
        contents = file.read(limit + 1)
    if len(contents) > limit:
        raise Problem(422, "This stored artifact is too large to inspect.")
    return contents


def _read_json(key: str) -> dict:
    contents = json.loads(_read_artifact(key, MAX_INDEX_BYTES))
    if not isinstance(contents, dict):
        raise ValueError("Invalid artifact")
    return contents


def _image_url(key: str) -> str:
    raw = _read_artifact(key, MAX_IMAGE_BYTES)
    with Image.open(BytesIO(raw), formats=["JPEG"]) as image:
        if image.width * image.height > 32_000_000:
            raise Problem(422, "This indexed frame is too large to inspect.")
        image.draft("RGB", (960, 960))
        image.thumbnail((960, 960))
        target = BytesIO()
        image.convert("RGB").save(target, "JPEG", quality=78)
    return "data:image/jpeg;base64," + b64encode(target.getvalue()).decode("ascii")


class ProjectTools:
    def __init__(self, project_id: str):
        self.project_id = project_id
        self.citations: dict[str, dict] = {}
        self.manifests: dict[str, list[float]] = {}
        self.image_count = 0

    def call(self, name: str, raw_arguments: str) -> tuple[dict, list[dict]]:
        spec = SPECS.get(name)
        if spec is None:
            return {"error": "Unknown video tool."}, []
        try:
            args = spec[0].model_validate_json(raw_arguments)
            if isinstance(args, VideoList):
                return self.list_videos(args.offset), []
            video = self._video(args.video_id)
            if isinstance(args, Motion):
                return self.motion(video, args.limit), []
            if isinstance(args, ExactFrame):
                return self.frames(video, args.frame, args.frame, 1)
            return self.frames(video, args.start_frame, args.end_frame, args.samples)
        except ValidationError:
            return {"error": "Invalid video tool arguments."}, []
        except Problem as error:
            return {"error": str(error)}, []
        except FileNotFoundError:
            return {"error": "An indexed artifact could not be found."}, []
        except (azure_storage.StorageError, Image.DecompressionBombError, OSError, TypeError, ValueError, KeyError) as error:
            logger.warning("Agent artifact read failed project_id=%s tool=%s error_type=%s",
                           self.project_id, name, type(error).__name__)
            return {"error": "A stored video artifact could not be read."}, []

    def list_videos(self, offset: int) -> dict:
        inventory = project_repository.video_inventory(self.project_id, offset, VIDEO_PAGE_SIZE)
        next_offset = offset + VIDEO_PAGE_SIZE
        return {**inventory, "next_offset": next_offset if next_offset < inventory["total_videos"] else None}

    def _video(self, video_id: str) -> dict:
        with database() as db:
            video = db.execute(
                """SELECT id, name, status, frame_count, media_key FROM videos
                   WHERE project_id = %s AND id = %s""", (self.project_id, video_id),
            ).fetchone()
        if not video:
            raise Problem(404, "Video is outside this project or no longer exists.")
        if video["status"] != "ready" or not video["media_key"]:
            raise Problem(409, "Wait for video preparation to finish before inspecting it.")
        return video

    def _citation(self, video: dict, frame: int, timestamp: float) -> dict:
        href = "/?" + urlencode({
            "project": self.project_id, "view": "video", "video": video["id"], "frame": frame,
        })
        return {"href": href, "video_name": video["name"], "frame": frame, "timestamp": timestamp}

    def motion(self, video: dict, limit: int) -> dict:
        with database() as db:
            saved = video_motion.latest_motion_run(db, video["id"])
            builds = [] if saved else db.execute(
                """SELECT settings, tracks_key FROM fish_builds WHERE project_id = %s AND video_id = %s
                     AND (settings::jsonb->>'motion_key' IS NOT NULL OR
                          (settings::jsonb->>'workflow' IS DISTINCT FROM 'guided' AND tracks_key IS NOT NULL))
                   ORDER BY created_at DESC, id DESC LIMIT 8""", (self.project_id, video["id"]),
            ).fetchall()
        intervals = _read_json(f"{saved['result_key']}/intervals.json")["intervals"] if saved else None
        for build in builds:
            settings = json.loads(build["settings"])
            if settings.get("workflow") == "guided":
                key = settings.get("motion_key")
                if not key:
                    continue
                intervals = _read_json(f"{key}/intervals.json").get("intervals", [])
            elif build["tracks_key"]:
                intervals = _read_json(build["tracks_key"]).get("intervals", [])
                intervals = [interval for interval in intervals if interval.get("score") is not None]
                if not intervals:
                    intervals = None
                    continue
            else:
                continue
            break
        if intervals is None:
            return {"video": video["name"], "intervals": [], "note": "No saved motion analysis for this video."}
        ranked = sorted(intervals, key=lambda row: row["rank"])[:limit]
        results = []
        for row in ranked:
            frame = row.get("peak_frame")
            time = row.get("peak_time")
            if frame is None or time is None:
                frame, time = row["start_frame"], row["start"]
            if not isinstance(frame, int) or frame < 0 or not math.isfinite(time):
                raise ValueError("Invalid motion peak")
            results.append({
                "rank": row["rank"], "start_frame": row["start_frame"], "end_frame": row["stop_frame"] - 1,
                "start_seconds": row["start"], "end_seconds": row["end"], "score": row["score"],
                "evidence": self._citation(video, frame, time),
            })
        self.citations.update((result["evidence"]["href"], result["evidence"]) for result in results)
        return {"video": video["name"], "intervals": results}

    def frames(self, video: dict, first: int, last: int, samples: int) -> tuple[dict, list[dict]]:
        video_id = video["id"]
        if video_id not in self.manifests:
            frames = _read_json(f"{video['media_key']}/manifest.json")["frames"]
            times = []
            for index, frame in enumerate(frames):
                timestamp = float(frame["time"])
                if index != frame["index"] or not math.isfinite(timestamp):
                    raise ValueError("Invalid frame index")
                times.append(timestamp)
            self.manifests[video_id] = times
        manifest = self.manifests[video_id]
        if not 0 <= first <= last < len(manifest):
            raise Problem(422, f"Choose a frame range between 0 and {len(manifest) - 1}.")
        count = min(samples, last - first + 1)
        if self.image_count + count > MAX_IMAGES:
            raise Problem(422, "The image limit for this answer was reached. Use the frames already returned.")
        indices = [first] if count == 1 else [
            first + (last - first) * step // (count - 1) for step in range(count)
        ]
        evidence = []
        images = []
        for index in indices:
            timestamp = manifest[index]
            jpeg = _image_url(f"{video['media_key']}/frames/{index:06d}.jpg")
            cite = self._citation(video, index, timestamp)
            evidence.append(cite)
            images.extend([
                {"type": "text", "text": f"{video['name']} — frame {index}, {timestamp:.3f}s, {cite['href']}"},
                {"type": "image_url", "image_url": {"url": jpeg}},
            ])
        self.image_count += count
        self.citations.update((cite["href"], cite) for cite in evidence)
        return {
            "requested_range": [first, last], "frames": evidence,
            "complete_coverage": count == last - first + 1,
        }, images
