"""Measure and rank motion on the video importer's indexed frames."""

import json
import math
import time
from pathlib import Path

import cv2
import numpy as np

from anemo_domain.store import MEGAFISH_ID, MEGAFISH_NAME

from .indexed_media import IndexedMedia, as_indexed_media
from .media import Progress

_CHART_LIMIT = 1200
_DETECTOR_INPUT_SIZE = 640


def _motion_signal(read_frame, frames, on_frame):
    subtractor = cv2.createBackgroundSubtractorKNN(detectShadows=True)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    signal = np.zeros(len(frames))
    for index in range(len(frames)):
        foreground = subtractor.apply(read_frame(index))
        if index:
            _, mask = cv2.threshold(foreground, 100, 255, cv2.THRESH_BINARY)
            mask = cv2.dilate(mask, kernel, iterations=2)
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            areas = (cv2.contourArea(c) for c in contours)
            signal[index] = sum(a for a in areas if a > 400)
        on_frame(index + 1, signal[:index + 1])
    return signal


def _rolling_median(values, window):
    windows = np.lib.stride_tricks.sliding_window_view(values, window)
    # np.median copies its input for partitioning. Limit peak scratch space on long clips.
    chunk = max(1, 1_000_000 // window)
    return np.concatenate([np.median(windows[i:i + chunk], axis=1) for i in range(0, len(windows), chunk)])


def _rank_motion(signal, edges):
    # For a single image both median windows have exactly one observation.
    period = np.median(np.diff(edges[:-1])) if len(signal) > 1 else 1.0
    radius = min(round(1.0 / period) // 2, (len(signal) - 1) // 2)
    smoothed = _rolling_median(np.pad(signal, radius, mode="edge"), 2 * radius + 1)
    first = int(np.searchsorted(edges[:-1], 0.5))
    first_quiet = min(first, len(signal) - 1)
    quiet_length = min(len(signal) - first_quiet, max(1, round(1.5 / period)))
    offset = first_quiet + int(np.argmin(_rolling_median(smoothed[first_quiet:], quiet_length)))
    quiet = smoothed[offset:offset + quiet_length]
    baseline = np.median(quiet)
    noise = 1.4826 * np.median(np.abs(quiet - baseline))
    onset = baseline + max(800, 6 * noise)
    end = baseline + max(400, 3 * noise)
    runs = []
    start = None
    for i in range(first, len(signal)):
        if start is None and smoothed[i] >= onset:
            start = i
        elif start is not None and smoothed[i] < end:
            runs.append((start, i))
            start = None
    if start is not None:
        runs.append((start, len(signal)))
    merged = []
    for start, stop in runs:
        if merged and edges[start] - edges[merged[-1][1]] <= 0.3:
            merged[-1] = (merged[-1][0], stop)
        else:
            merged.append((start, stop))
    intervals = []
    for start, stop in merged:
        if edges[stop] - edges[start] < 0.3:
            continue
        score = np.dot(np.maximum(smoothed[start:stop] - baseline, 0), np.diff(edges[start:stop + 1]))
        area = smoothed[start:stop]
        peaks = start + np.flatnonzero(area == area.max())
        peak = int(peaks[np.argmax(signal[peaks])])
        intervals.append({"start_frame": start, "stop_frame": stop, "start": float(edges[start]),
                          "end": float(edges[stop]), "score": float(score),
                          "peak_frame": peak, "peak_time": float(edges[peak])})
    intervals.sort(key=lambda interval: -interval["score"])
    for rank, interval in enumerate(intervals, 1):
        interval["rank"] = rank
    thresholds = {"baseline": float(baseline), "start_threshold": float(onset),
                  "end_threshold": float(end), "quiet_start": float(edges[offset]),
                  "quiet_end": float(edges[offset + quiet_length])}
    return intervals, smoothed, thresholds


def _motion_points(frames, raw, smoothed=None):
    count = len(raw)
    if count <= _CHART_LIMIT:
        indices = range(count)
    elif smoothed is None:
        # The live trace has a bounded payload even before ranking is complete.
        indices = np.linspace(0, count - 1, _CHART_LIMIT, dtype=int)
    else:
        # Preserve spikes and valleys in both traces when reducing a long recording.
        width = math.ceil(count / ((_CHART_LIMIT - 2) // 4))
        extrema = {0, count - 1}
        for start in range(0, count, width):
            for series in (raw, smoothed):
                window = series[start:start + width]
                extrema.update((start + int(window.argmin()), start + int(window.argmax())))
        indices = sorted(extrema)
    return [{"frame": int(i), "time": frames[i]["time"], "raw": float(raw[i]),
             "smoothed": float(smoothed[i]) if smoothed is not None else None} for i in indices]


def load_timeline(media: Path | IndexedMedia, settings: dict) -> tuple[list[dict], dict]:
    """Read the indexed frames and initialize their analysis timeline."""
    manifest = as_indexed_media(media).read_manifest()
    frames = manifest["frames"]
    if not frames:
        raise ValueError("Video has no indexed frames.")
    scope = settings.get("interval_scope", "top")
    if scope not in ("top", "all", "full"):
        raise ValueError("Unknown motion interval scope.")
    confidence = settings.get("detector_confidence", 0.2)
    if not 0 < confidence <= 1:
        raise ValueError("Fish detection confidence must be greater than 0 and at most 1.")
    fps = settings.get("sample_fps", 5)
    if fps is not None and not 0 < fps <= 60:
        raise ValueError("Select every frame or a sample rate greater than 0 and at most 60 fps.")

    motion = {
        "method": "KNN",
        "processed_frames": 0,
        "points": [],
        "baseline": None,
        "start_threshold": None,
        "end_threshold": None,
        "quiet_start": None,
        "quiet_end": None,
    }
    timeline = {
        "version": 1,
        "stage": "motion",
        "interval_scope": scope,
        "duration": manifest["duration"],
        "frame_count": len(frames),
        "motion": motion,
        "intervals": [],
        "interval_count": 0,
        "detector": {
            "name": settings.get("model_name", MEGAFISH_NAME),
            "model_id": settings.get("model_id", MEGAFISH_ID),
            "confidence": confidence,
            "sample_fps": fps,
            "input_size": _DETECTOR_INPUT_SIZE,
        },
        "sample_total": 0,
        "sampled_frames": 0,
        "detection_count": 0,
        "track_count": 0,
        "samples": [],
        "chosen": [],
        "chosen_count": 0,
        "peak_score": None,
        "peak_frame": None,
    }
    return frames, timeline


class MotionTimelineWriter:
    """Replace the timeline atomically and limit intermediate updates to once a second."""

    def __init__(self, out: Path, timeline: dict):
        out.mkdir(parents=True, exist_ok=True)
        self._out = out
        self._timeline = timeline
        self._next_write = 0.0

    def publish(self) -> None:
        temporary = self._out / "timeline.tmp"
        content = json.dumps(self._timeline, separators=(",", ":"), allow_nan=False)
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(self._out / "timeline.json")
        self._next_write = time.monotonic() + 1

    def due(self) -> bool:
        return time.monotonic() >= self._next_write


def measure_intervals(
    media: Path | IndexedMedia, frames: list[dict], timeline: dict, writer: MotionTimelineWriter, report: Progress
) -> list[dict]:
    """Publish motion progress and rank the intervals across all indexed frames."""
    motion = timeline["motion"]

    def motion_progress(processed, raw):
        motion["processed_frames"] = processed
        if writer.due():
            motion["points"] = _motion_points(frames, raw)
            writer.publish()
        report(processed / len(frames), "Measuring total motion contour area")

    writer.publish()
    signal = _motion_signal(as_indexed_media(media).read_frame, frames, motion_progress)
    edges = np.array([frame["time"] for frame in frames] + [timeline["duration"]])
    intervals, smoothed, thresholds = _rank_motion(signal, edges)
    motion.update(thresholds, processed_frames=len(frames), points=_motion_points(frames, signal, smoothed))
    return intervals


def analyze_motion(media: Path | IndexedMedia, out: Path, settings: dict, report: Progress) -> dict:
    """Write the live motion timeline and the final ranked intervals."""
    frames, timeline = load_timeline(media, settings)
    writer = MotionTimelineWriter(out, timeline)
    intervals = measure_intervals(media, frames, timeline, writer, report)
    for interval in intervals:
        interval["selected"] = False
    timeline.update(stage="complete", intervals=intervals[:_CHART_LIMIT], interval_count=len(intervals))
    writer.publish()
    (out / "intervals.json").write_text(json.dumps({"intervals": intervals}, allow_nan=False), encoding="utf-8")
    return {"intervals": len(intervals)}
