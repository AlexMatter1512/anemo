"""Associate sampled fish boxes and rank crop candidates on indexed project frames."""

from math import ceil, floor, log1p

import cv2
import numpy as np


def _match_quality(predicted, observed):
    """Score overlap and center distance, scaled by the sizes of both boxes."""
    predicted_size = predicted[2:] - predicted[:2]
    observed_size = observed[2:] - observed[:2]
    intersection_size = np.maximum(
        0, np.minimum(predicted[2:], observed[2:]) - np.maximum(predicted[:2], observed[:2])
    )
    intersection = np.prod(intersection_size)
    predicted_area = np.prod(predicted_size)
    observed_area = np.prod(observed_size)
    overlap = intersection / (predicted_area + observed_area - intersection)
    center_offset = (observed[:2] + observed[2:] - predicted[:2] - predicted[2:]) / 2
    distance = np.linalg.norm(center_offset / np.maximum(predicted_size, observed_size))
    area_ratio = min(predicted_area, observed_area) / max(predicted_area, observed_area)
    if overlap < 0.1 and (distance >= 0.55 or area_ratio < 0.25):
        return 0
    return overlap + 0.3 * max(0, 1 - distance / 0.55)


def _crop_quality(frame, box, score):
    x0, y0, x1, y1 = box
    width, height = frame.shape[1], frame.shape[0]
    partial = x0 == 0 or y0 == 0 or x1 == width or y1 == height
    # Measure detail in the middle of the detection to reduce background influence.
    inset_x, inset_y = (x1 - x0) // 10, (y1 - y0) // 10
    center = frame[y0 + inset_y:y1 - inset_y, x0 + inset_x:x1 - inset_x]
    gray = cv2.cvtColor(center, cv2.COLOR_BGR2GRAY)
    denoised = cv2.GaussianBlur(gray, (3, 3), 0.7)
    sharpness = cv2.Laplacian(denoised, cv2.CV_32F).var()
    area = (x1 - x0) * (y1 - y0)
    quality = log1p(sharpness) + 0.5 * log1p(area) + score
    return not partial, quality


class FishCropTracker:
    """Keep every observed box plus a bounded set of reproducible crop coordinates."""

    def __init__(self, first_id=1, max_gap_seconds=0.6, padding=0.1):
        if not np.isfinite(max_gap_seconds) or max_gap_seconds <= 0:
            raise ValueError("max_gap_seconds must be positive and finite.")
        if not np.isfinite(padding) or padding < 0:
            raise ValueError("padding must be nonnegative and finite.")
        self.max_gap_seconds = max_gap_seconds
        self.padding = padding
        self._active = {}
        self._candidates = {}
        self._observations = {}
        self._next_id = first_id

    def update(self, frame_bgr, frame_index, timestamp, boxes, scores, labels=None):
        """Associate xyxy boxes from one frame in original-pixel coordinates."""
        height, width = frame_bgr.shape[:2]
        detections = []
        for i, (box, score) in enumerate(zip(boxes, scores, strict=True)):
            if not np.isfinite(box).all() or not np.isfinite(score):
                continue
            x0, y0, x1, y1 = box
            box = (max(0, floor(x0)), max(0, floor(y0)), min(width, ceil(x1)), min(height, ceil(y1)))
            if box[0] < box[2] and box[1] < box[3]:
                details = {"detector_label": labels[i]} if labels is not None else {}
                detections.append({"box": box, "score": float(score), **details})

        self._active = {
            track_id: track for track_id, track in self._active.items()
            if timestamp - track["timestamp"] <= self.max_gap_seconds
        }
        matches = []
        for track_id, track in self._active.items():
            old_box = track["box"]
            dt = timestamp - track["timestamp"]
            predicted = old_box if track["velocity"] is None else old_box + np.tile(track["velocity"] * dt, 2)
            for index, detection in enumerate(detections):
                box = np.asarray(detection["box"])
                quality = max(_match_quality(predicted, box), 0.8 * _match_quality(old_box, box))
                if quality > 0:
                    matches.append((quality, track_id, index))
        used = set()
        for _, track_id, index in sorted(matches, key=lambda match: -match[0]):
            if track_id not in used and "track_id" not in detections[index]:
                detections[index]["track_id"] = track_id
                used.add(track_id)

        for detection in detections:
            box = np.asarray(detection["box"])
            velocity = None
            if "track_id" in detection:
                old = self._active[detection["track_id"]]
                dt = timestamp - old["timestamp"]
                if dt > 0:
                    offsets = box - old["box"]
                    measured = (offsets[:2] + offsets[2:]) / (2 * dt)
                    velocity = measured if old["velocity"] is None else 0.7 * measured + 0.3 * old["velocity"]
            else:
                detection["track_id"] = self._next_id
                self._next_id += 1
            track_id = detection["track_id"]
            self._active[track_id] = {"box": box, "timestamp": timestamp, "velocity": velocity}
            self._observations.setdefault(track_id, []).append({
                "frame": frame_index, "box": detection["box"], "score": detection["score"],
                **({"detector_label": detection["detector_label"]} if "detector_label" in detection else {}),
            })
            self._record_crop(frame_bgr, frame_index, timestamp, detection)
        return detections

    def _record_crop(self, frame, frame_index, timestamp, detection):
        views = self._candidates.setdefault(detection["track_id"], [])
        box = detection["box"]
        quality = _crop_quality(frame, box, detection["score"])
        capacity = 24
        if len(views) == capacity and quality <= (not views[-1]["partial"], views[-1]["quality"]):
            return
        x0, y0, x1, y1 = box
        pad_x = ceil(self.padding * (x1 - x0))
        pad_y = ceil(self.padding * (y1 - y0))
        left, top = max(0, x0 - pad_x), max(0, y0 - pad_y)
        right, bottom = min(frame.shape[1], x1 + pad_x), min(frame.shape[0], y1 + pad_y)
        views.append({
            "id": f"{detection['track_id']}-{frame_index}", "frame": frame_index,
            "time": float(timestamp), "partial": not quality[0], "quality": float(quality[1]),
            "box": box, "crop_box": (left, top, right, bottom), "score": detection["score"],
        })
        views.sort(key=lambda view: (not view["partial"], view["quality"]), reverse=True)
        del views[capacity:]

    def tracks(self, limit=3, min_spacing_seconds=0.2):
        """Prefer whole fish and temporally distinct views when selecting defaults."""
        tracks = []
        for track_id, views in self._candidates.items():
            chosen = []
            selected_ids = set()
            for partial, spacing in (
                (False, min_spacing_seconds), (False, 0), (True, min_spacing_seconds), (True, 0)
            ):
                for view in views:
                    if len(chosen) >= limit:
                        break
                    if view["partial"] != partial or view["id"] in selected_ids:
                        continue
                    if all(abs(view["time"] - other["time"]) >= spacing for other in chosen):
                        chosen.append(view)
                        selected_ids.add(view["id"])
            tracks.append({
                "id": str(track_id), "observations": self._observations[track_id],
                "candidates": views, "selected": [view["id"] for view in chosen],
            })
        return tracks
