"""Validate an uploaded checkpoint in a short-lived, weights-only CPU process."""

import json
import os
import sys
from pathlib import Path


def inspect(path):
    os.environ.update(
        ULTRALYTICS_SAFE_LOAD="true",
        TORCH_FORCE_WEIGHTS_ONLY_LOAD="1",
        YOLO_AUTOINSTALL="false",
        YOLO_OFFLINE="true",
    )
    import numpy as np
    from ultralytics import YOLO

    model = YOLO(str(path), verbose=False)
    if model.task != "detect":
        raise ValueError("A detection checkpoint is required.")
    names = model.names
    if not names or set(names) != set(range(len(names))):
        raise ValueError("Invalid detector class map.")
    classes = [str(names[index]).strip() for index in range(len(names))]
    if not all(classes):
        raise ValueError("Empty detector class name.")
    model.predict(np.zeros((64, 64, 3), dtype=np.uint8), imgsz=64, device="cpu", verbose=False)
    (path.parent / "summary.json").write_text(json.dumps({"origin": "imported", "classes": classes}))


if __name__ == "__main__":
    inspect(Path(sys.argv[1]))
