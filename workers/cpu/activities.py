import asyncio
import json
from contextlib import suppress
from pathlib import Path

from temporalio import activity
from temporalio.exceptions import ApplicationError

from shared import VideoProbeResult
from shared.store import artifact

from .media import VIDEO_INPUT, duration_seconds


@activity.defn
async def cpu_worker_ready() -> str:
    """Confirm the CPU worker can execute an activity on its queue."""
    return "ok"


def _video_source(source_key: str) -> Path:
    try:
        source = artifact(source_key)
    except ValueError:
        raise ApplicationError("Invalid video artifact key.", non_retryable=True) from None
    if not source.is_file():
        raise ApplicationError("Video artifact was not found.", non_retryable=True)
    return source


@activity.defn
async def probe_video(source_key: str) -> VideoProbeResult:
    """Read the dimensions and duration in seconds of a stored video."""
    source = _video_source(source_key)
    try:
        process = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v", "error",
            *VIDEO_INPUT,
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
    duration = duration_seconds(video.get("duration")) or duration_seconds(
        metadata.get("format", {}).get("duration")
    )
    return {"width": width, "height": height, "duration": duration}
