"""Build one fish track from SAM prompts."""

import json

from cpu.datasets import mask_pixel_box
from cpu.indexed_media import open_indexed_media
from anemo_domain import azure_storage
from anemo_domain import store as s

from .tracking import track_indexed


def compute(params, out, report):
    connection = azure_storage.connection_string()
    key = params["document"]
    document = azure_storage.read_json(key, connection=connection) if connection else s.read_json(key)
    with open_indexed_media(params["media"]) as media:
        manifest = media.read_manifest()
        first, last = params.get("start_frame", 0), params.get("end_frame", len(manifest["frames"]) - 1)
        doc = {**document, "frame_range": [first, last]}
        summary = track_indexed(manifest, media.stage_frame, doc, params["mode"], params["frame"], out, report)
    indices = range(first, last + 1) if params["mode"] == "propagate" else [params["frame"]]
    boxes = []
    for index in indices:
        mask = json.loads((out / "masks" / f"{index}.json").read_text())["fish"]
        box = mask_pixel_box(mask, manifest["width"], manifest["height"])
        if box:
            boxes.append({"frame": index, "box": box})
    (out / "boxes.json").write_text(json.dumps(boxes, separators=(",", ":")))
    return {**summary, "observed_frames": len(boxes)}
