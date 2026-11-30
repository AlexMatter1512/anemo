"""Build one fish track from SAM prompts."""

import json

from cpu.datasets import mask_pixel_box
from anemo_domain import store as s

from .tracking import track


def compute(params, out, report):
    media = s.artifact(params["media"])
    manifest = json.loads((media / "manifest.json").read_text())
    first, last = params.get("start_frame", 0), params.get("end_frame", len(manifest["frames"]) - 1)
    doc = {**s.read_json(params["document"]), "frame_range": [first, last]}
    summary = track(media, doc, params["mode"], params["frame"], out, report)
    indices = range(first, last + 1) if params["mode"] == "propagate" else [params["frame"]]
    boxes = []
    for index in indices:
        mask = json.loads((out / "masks" / f"{index}.json").read_text())["fish"]
        box = mask_pixel_box(mask, manifest["width"], manifest["height"])
        if box:
            boxes.append({"frame": index, "box": box})
    (out / "boxes.json").write_text(json.dumps(boxes, separators=(",", ":")))
    return {**summary, "observed_frames": len(boxes)}
