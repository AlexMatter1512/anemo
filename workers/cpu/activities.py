import asyncio
import json
import math
import os
from contextlib import suppress
from pathlib import Path

from temporalio import activity
from temporalio.exceptions import ApplicationError

DEFAULT_STUDIO_HOME = Path(__file__).resolve().parents[2] / ".studio"
# Use the reference stack's self-contained video formats.
VIDEO_FORMATS = "mov,matroska,webm,avi,asf,flv,mpeg,mpegts,ogg,m4v,h264,hevc"


@activity.defn
async def cpu_worker_ready() -> str:
    """Confirm the CPU worker can execute an activity on its queue."""
    return "ok"


def _video_source(source_key: str) -> Path:
    root = Path(
        os.getenv("STUDIO_ARTIFACT_ROOT") or os.getenv("STUDIO_HOME") or DEFAULT_STUDIO_HOME
    ).resolve()
    key = Path(source_key)
    source = (root / key).resolve()
    if key.is_absolute() or source == root or not source.is_relative_to(root):
        raise ApplicationError("Invalid video artifact key.", non_retryable=True)
    if not source.is_file():
        raise ApplicationError("Video artifact was not found.", non_retryable=True)
    return source


def _duration_seconds(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


@activity.defn
async def probe_video(source_key: str) -> dict[str, int | float | None]:
    """Read the dimensions and duration in seconds of a stored video."""
    source = _video_source(source_key)
    try:
        process = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v", "error",
            "-protocol_whitelist", "file,pipe",
            "-format_whitelist", VIDEO_FORMATS,
            "-select_streams", "V:0",
            "-show_entries", "stream=width,height,duration:format=duration",
            "-of", "json",
            str(source),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise ApplicationError(
            "FFprobe is missing from the CPU worker's PATH.", non_retryable=True
        ) from None

    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=15)
    except TimeoutError:
        raise ApplicationError("FFprobe timed out while reading video metadata.") from None
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()

    if process.returncode != 0:
        raise ApplicationError("FFprobe could not read the video.", non_retryable=True)

    metadata = json.loads(output)
    streams = metadata.get("streams", [])
    if not streams:
        raise ApplicationError("The file contains no video stream.", non_retryable=True)
    video = streams[0]
    width = video.get("width", 0)
    height = video.get("height", 0)
    if width <= 0 or height <= 0:
        raise ApplicationError("The video does not report valid dimensions.", non_retryable=True)
    duration = _duration_seconds(video.get("duration")) or _duration_seconds(
        metadata.get("format", {}).get("duration")
    )
    return {"width": width, "height": height, "duration": duration}
