"""Normalize uploaded video and generate its frame-accurate playback index."""

from __future__ import annotations

import json
import math
import subprocess
import tempfile
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO


Progress = Callable[[float, str], None]
# Accept self-contained video containers. Playlist demuxers can reference unrelated files.
VIDEO_FORMATS = "mov,matroska,webm,avi,asf,flv,mpeg,mpegts,ogg,m4v,h264,hevc"
VIDEO_INPUT = ["-protocol_whitelist", "file,pipe", "-format_whitelist", VIDEO_FORMATS]
STREAM_INPUT = ["-protocol_whitelist", "http,tcp", "-format_whitelist", VIDEO_FORMATS, "-http_proxy", ""]


@dataclass(frozen=True)
class VideoStreams:
    video_index: int
    audio_index: int | None
    audio_delay: float
    duration: float | None
    width: int | None = None
    height: int | None = None


def duration_seconds(value: str | float | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds > 0 else None


def _probe(path: Path, *options: str) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", *VIDEO_INPUT, *options,
         "-of", "json", str(path.resolve())],
        capture_output=True, text=True,
    )
    if result.returncode:
        raise ValueError(f"Cannot read video: {result.stderr.strip()[-1500:]}")
    return json.loads(result.stdout)


def _ffmpeg(args: list[str], on_time: Callable[[float], None]) -> None:
    # Keep diagnostics out of the progress pipe even for noisy/corrupt uploads.
    with tempfile.TemporaryFile(mode="w+") as errors:
        command = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error",
                   "-xerror", "-progress", "pipe:1", "-nostats", *args]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, text=True) as process:
            try:
                assert process.stdout is not None
                for line in process.stdout:
                    if line.startswith("out_time_us="):
                        value = line.strip().split("=", 1)[1]
                        if value.lstrip("-").isdigit():
                            on_time(max(0, int(value)) / 1_000_000)
            except BaseException:
                process.kill()
                raise
            if process.wait():
                errors.seek(0)
                raise ValueError(f"Video conversion failed: {errors.read()[-1500:].strip()}")


def _fraction(seconds: float, duration: float) -> float:
    return min(seconds / duration, 1.0) if duration > 0 else 0.0


def _local_streams(source: Path) -> VideoStreams:
    info = _probe(source, "-show_streams", "-show_format")
    videos = [s for s in info.get("streams", []) if s["codec_type"] == "video"
              and not s.get("disposition", {}).get("attached_pic")]
    if not videos:
        raise ValueError("The uploaded file contains no video stream.")
    video = videos[0]
    duration = duration_seconds(video.get("duration")) or duration_seconds(
        info.get("format", {}).get("duration")
    )
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    delay = float(audio.get("start_time", 0)) - float(video.get("start_time", 0)) if audio else 0
    return VideoStreams(video["index"], audio["index"] if audio else None, delay, duration)


class _ProbeSource:
    """Keep transport exceptions out of PyAV diagnostics."""

    def __init__(self, source: BinaryIO):
        self.source = source

    def read(self, size: int) -> bytes:
        try:
            return self.source.read(size)
        except Exception:
            raise OSError("Could not read the video source.") from None

    def seek(self, offset: int, whence: int) -> int:
        return self.source.seek(offset, whence)

    def tell(self) -> int:
        return self.source.tell()


def read_stream_metadata(source: BinaryIO) -> VideoStreams:
    """Read the first video and audio streams using only seekable file access."""
    import av

    def reject_external_input(*_args):
        raise ValueError("Video containers must be self-contained.")

    def seconds(stream, timestamp: int | None) -> float | None:
        return float(timestamp * stream.time_base) if timestamp is not None and stream.time_base else None

    try:
        with av.open(
            _ProbeSource(source), options={"format_whitelist": VIDEO_FORMATS}, io_open=reject_external_input,
        ) as container:
            video = next((stream for stream in container.streams.video
                          if not stream.disposition & av.stream.Disposition.attached_pic), None)
            if video is None:
                raise ValueError("The file contains no video stream.")
            audio = next(iter(container.streams.audio), None)
            duration = duration_seconds(seconds(video, video.duration))
            if duration is None and container.duration is not None:
                duration = duration_seconds(container.duration / av.time_base)
            delay = 0.0
            if audio is not None:
                delay = (seconds(audio, audio.start_time) or 0) - (seconds(video, video.start_time) or 0)
            codec = video.codec_context
            return VideoStreams(
                video.index, audio.index if audio is not None else None, delay, duration,
                codec.width if codec is not None else None, codec.height if codec is not None else None,
            )
    except av.FFmpegError:
        raise ValueError("PyAV could not read the video.") from None


def prepare_video(source: Path | BinaryIO, out: Path, report: Progress) -> dict:
    """Write a normalized H.264 preview, its exact frame index, and SAM JPEGs."""
    report(0, "Reading video")
    if isinstance(source, Path):
        streams = _local_streams(source)
        input_options = VIDEO_INPUT
        input_location = nullcontext(str(source.resolve()))
    else:
        from .video_input import seekable_video_url

        streams = read_stream_metadata(source)
        input_options = STREAM_INPUT
        input_location = seekable_video_url(source)

    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    preview = out / "preview.mp4"
    # FFmpeg autorotates the decoded stream. Bake in the display aspect ratio
    # as square pixels so browser overlays use the same geometry as SAM/YOLO.
    vf = ("setpts=PTS-STARTPTS,"
          "scale=w='max(2,2*round(iw*if(gt(sar,0),sar,1)/2))':h='max(2,2*round(ih/2))',"
          "setsar=1")
    with input_location as location:
        args = [
            *input_options, "-i", location, "-map", f"0:{streams.video_index}",
            "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-pix_fmt", "yuv420p", "-fps_mode:v", "passthrough", "-enc_time_base:v", "1:1000000",
            "-video_track_timescale", "1000000",
        ]
        if streams.audio_index is not None:
            args.extend(["-map", f"0:{streams.audio_index}", "-c:a", "aac", "-af",
                         f"asetpts=PTS-STARTPTS+({streams.audio_delay})/TB,atrim=start=0,apad", "-shortest"])
        args.extend(["-map_metadata", "-1", "-movflags", "+faststart", str(preview)])
        _ffmpeg(args, lambda t: report(0.55 * _fraction(t, streams.duration or 0), "Preparing playback video"))

    report(0.55, "Indexing presentation timestamps")
    index = _probe(preview, "-select_streams", "v:0", "-show_frames", "-show_streams",
                   "-show_entries", "stream=width,height,duration:frame=best_effort_timestamp_time,duration_time")
    stream = index["streams"][0]
    timestamps = [float(frame["best_effort_timestamp_time"]) for frame in index["frames"]]
    if not timestamps or any(b <= a for a, b in zip(timestamps, timestamps[1:])):
        raise ValueError("Video has no frames or has invalid presentation timestamps.")
    duration = float(stream["duration"])
    frames = [{"index": i, "time": start, "duration": end - start}
              for i, (start, end) in enumerate(zip(timestamps, [*timestamps[1:], duration]))]
    # Keep the preview's time base so closely spaced VFR frames get distinct MJPEG timestamps.
    _ffmpeg(
        ["-protocol_whitelist", "file,pipe", "-i", str(preview), "-map", "0:v:0", "-an",
         "-fps_mode:v", "passthrough", "-enc_time_base:v", "demux",
         "-q:v", "2", "-start_number", "0", str(frames_dir / "%06d.jpg")],
        lambda t: report(0.55 + 0.44 * _fraction(t, duration), "Preparing annotation frames"),
    )
    if len(list(frames_dir.glob("*.jpg"))) != len(frames):
        raise ValueError("Decoded frame count differs from the playback index.")
    summary = {"width": stream["width"], "height": stream["height"], "frame_count": len(frames),
               "duration": duration}
    (out / "manifest.json").write_text(json.dumps({**summary, "frames": frames}), encoding="utf-8")
    report(1, "Video ready")
    return summary


def read_indexed_frame(media: Path, index: int):
    import cv2

    path = media / "frames" / f"{index:06d}.jpg"
    image = cv2.imread(str(path))
    if image is None:
        raise ValueError(f"Could not decode indexed frame {index}.")
    return image
