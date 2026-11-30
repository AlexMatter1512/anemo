"""FathomNet MegaFishDetector v0, a single-class YOLOv5s detector.

Weights by Yang, Cai, Jamieson, and Girdhar (WARPLab/WHOI), MIT license.
Source: https://github.com/warplab/megafishdetector
ONNX export: https://zenodo.org/records/23992557
"""

import hashlib
from io import BytesIO
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZipFile

import cv2
import numpy as np

from anemo_domain.store import MEGAFISH_ID

INPUT_SIZE = 640
_ASSET = MEGAFISH_ID
_ARCHIVE_URL = f"https://zenodo.org/records/23992557/files/marine_imagery__detector__{_ASSET}.zip?download=1"
_SHA256 = "ca34a78b2ad2454316ebe9eb09e664e145316a4b4c67034d7e5fdc5def32a250"


def verified_weights_path():
    """Return the checksum-verified ONNX file, downloading it on first use."""
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "anemo"
    path = cache / f"{_ASSET}.onnx"
    if path.is_file():
        weights = path.read_bytes()
        if hashlib.sha256(weights).hexdigest() == _SHA256:
            return path

    with urlopen(_ARCHIVE_URL, timeout=60) as response, ZipFile(BytesIO(response.read())) as archive:
        weights = archive.read(f"{_ASSET}/1/model.onnx")
    if hashlib.sha256(weights).hexdigest() != _SHA256:
        raise ValueError("Downloaded FathomNet weights do not match the pinned ONNX checksum.")

    cache.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=cache, delete=False) as partial:
        temp_path = Path(partial.name)
        try:
            partial.write(weights)
            partial.close()
            temp_path.replace(path)
        finally:
            temp_path.unlink(missing_ok=True)
    return path


class FishDetector:
    """Run the FathomNet fish box detector on a BGR OpenCV frame."""

    def __init__(self, model_path=None):
        path = Path(model_path) if model_path is not None else verified_weights_path()
        self.net = cv2.dnn.readNetFromONNX(str(path))
        self.peak_score = None

    def predict(self, frame_bgr, confidence=0.2):
        """Return arrays of source-frame xyxy boxes and corresponding confidence scores."""
        if not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1.")
        height, width = frame_bgr.shape[:2]
        scale = INPUT_SIZE / max(height, width)
        resized_width = max(1, round(width * scale))
        resized_height = max(1, round(height * scale))
        left = (INPUT_SIZE - resized_width) // 2
        top = (INPUT_SIZE - resized_height) // 2
        canvas = np.full((INPUT_SIZE, INPUT_SIZE, 3), 114, dtype=np.uint8)
        canvas[top:top + resized_height, left:left + resized_width] = cv2.resize(
            frame_bgr, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR
        )
        self.net.setInput(cv2.dnn.blobFromImage(canvas, scalefactor=1 / 255, swapRB=True))
        raw = self.net.forward()[0]
        # YOLOv5 emits center xy, size, objectness, and the fish class probability.
        scores = raw[:, 4] * raw[:, 5]
        finite = scores[np.isfinite(scores)]
        self.peak_score = float(finite.max()) if finite.size else None
        keep = scores >= confidence
        scores = scores[keep]
        centers, sizes = raw[keep, :2], raw[keep, 2:4]
        boxes = np.column_stack((centers - sizes / 2, centers + sizes / 2))
        boxes[:, [0, 2]] = np.clip((boxes[:, [0, 2]] - left) * width / resized_width, 0, width)
        boxes[:, [1, 3]] = np.clip((boxes[:, [1, 3]] - top) * height / resized_height, 0, height)
        sizes = boxes[:, 2:] - boxes[:, :2]
        valid = np.all(sizes > 0, axis=1)
        boxes, sizes, scores = boxes[valid], sizes[valid], scores[valid]
        xywh = np.column_stack((boxes[:, :2], sizes))
        indices = np.asarray(cv2.dnn.NMSBoxes(xywh.tolist(), scores.tolist(), 0.0, 0.45), dtype=int)
        return boxes[indices.reshape(-1)], scores[indices.reshape(-1)]
