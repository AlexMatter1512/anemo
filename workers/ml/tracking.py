"""Windowed SAM 2.1 point-prompt tracking on the indexed project frames."""

from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from cpu.media import Progress
from anemo_domain.store import artifact

from .detection import _device


def encode_mask(mask) -> dict:
    import numpy as np

    pixels = np.asarray(mask, dtype=bool)
    flat = pixels.ravel(order="C")
    transitions = np.flatnonzero(flat[1:] != flat[:-1]) + 1
    counts = np.diff(np.concatenate(([0], transitions, [flat.size]))).tolist()
    if flat[0]:
        counts.insert(0, 0)
    return {"size": list(pixels.shape), "counts": counts}


def _load_predictor(device):
    from sam2.build_sam import build_sam2_video_predictor

    checkpoint = os.environ.get("STUDIO_SAM2_CHECKPOINT")
    cached = artifact("models/sam2.1_hiera_tiny.pt")
    if not checkpoint and cached.is_file():
        checkpoint = str(cached)
    if not checkpoint:
        from huggingface_hub import hf_hub_download

        checkpoint = hf_hub_download("facebook/sam2.1-hiera-tiny", "sam2.1_hiera_tiny.pt")
    return build_sam2_video_predictor(
        "configs/sam2.1/sam2.1_hiera_t.yaml", checkpoint, device=device,
        # The optional CUDA extension fills holes and is unnecessary for tracking.
        hydra_overrides_extra=["++model.add_all_frames_to_correct_as_cond=true"],
        apply_postprocessing=False,
    )


def _group_prompts(annotation, count):
    objects = {str(obj["id"]) for obj in annotation["objects"]}
    grouped = defaultdict(lambda: defaultdict(list))
    for click in annotation["prompts"]:
        obj = str(click["object_id"])
        index = click["frame"]
        if obj not in objects or not isinstance(index, int) or not 0 <= index < count:
            raise ValueError("Click references an unknown object or frame.")
        if not all(math.isfinite(click[k]) and 0 <= click[k] <= 1 for k in ("x", "y")):
            raise ValueError("Click coordinates must be between zero and one.")
        grouped[obj][index].append(click)
    if not grouped:
        raise ValueError("Click an object before starting SAM 2.")
    return grouped


def _has_positive(clicks):
    return any(point["positive"] for point in clicks)


def _apply_clicks(predictor, state, clicks, index, width, height):
    _, _, logits = predictor.add_new_points_or_box(
        state, frame_idx=index, obj_id=1,
        points=[[min(width - 1, p["x"] * width), min(height - 1, p["y"] * height)] for p in clicks],
        labels=[int(p["positive"]) for p in clicks],
    )
    return (logits[0, 0] > 0).cpu().numpy()


def _track_path(predictor, stage_frame, points, start, stop, manifest, window, emit, *, scratch):
    """Propagate from one positive prompt in chronological, overlapping SAM windows."""
    import torch

    direction = 1 if stop >= start else -1
    cursor = start
    carry = None
    while True:
        end = cursor + direction * min(abs(stop - cursor), window - 1)
        first, last = sorted((cursor, end))
        with tempfile.TemporaryDirectory(prefix="sam-frames-", dir=scratch) as folder:
            for index in range(first, last + 1):
                local_frame = Path(folder, f"{index - first:06}.jpg")
                stage_frame(index, local_frame)
            # SAM 2 makes nonblocking state transfers. Offloading its Metal state
            # to CPU can return stale mask tensors even after a GPU synchronize.
            state = predictor.init_state(
                video_path=folder, offload_video_to_cpu=True, offload_state_to_cpu=predictor.device.type != "mps",
            )
            if carry is None:
                carry = _apply_clicks(predictor, state, points[start], cursor - first,
                                      manifest["width"], manifest["height"])
                emit(start, carry)
            else:
                predictor.add_new_mask(state, frame_idx=cursor - first, obj_id=1, mask=torch.as_tensor(carry))

            # Negative-only edits need a tracked mask to refine. Apply them at their
            # exact frame before continuing the current pass.
            current = cursor
            while current != end:
                target = next((i for i in range(current + direction, end + direction, direction)
                               if i in points), end)
                for local, _, logits in predictor.propagate_in_video(
                    state, start_frame_idx=current - first,
                    max_frame_num_to_track=abs(target - current), reverse=direction < 0,
                ):
                    index = first + local
                    if index == current:
                        continue
                    carry = (logits[0, 0] > 0).cpu().numpy()
                    if index in points:
                        carry = _apply_clicks(predictor, state, points[index], local,
                                              manifest["width"], manifest["height"])
                    emit(index, carry)
                current = target
            del state
        if end == stop:
            return
        cursor = end


def _paths(grouped, first_frame, last_frame, mode, frame):
    # Every frame with a foreground click can reacquire a lost object independently.
    # Assign each output frame to its nearest such prompt (earlier wins a tie).
    for obj, points in grouped.items():
        anchors = sorted(index for index, clicks in points.items() if _has_positive(clicks))
        if not anchors:
            raise ValueError(f"Object {obj} requires at least one foreground click.")
        if mode == "preview":
            anchor = min(anchors, key=lambda i: abs(i - frame))
            yield obj, points, anchor, frame, True
            continue

        for pos, anchor in enumerate(anchors):
            first = first_frame if pos == 0 else (anchors[pos - 1] + anchor) // 2 + 1
            last = last_frame if pos + 1 == len(anchors) else (anchor + anchors[pos + 1]) // 2
            if first < anchor:
                yield obj, points, anchor, first, True
            if last > anchor or first == anchor:
                yield obj, points, anchor, last, first == anchor


def _track(predictor, stage_frame, grouped, mode, frame, manifest, window, out, report, frame_range=None):
    count = len(manifest["frames"])
    first_frame, last_frame = frame_range or (0, count - 1)
    paths = list(_paths(grouped, first_frame, last_frame, mode, frame))
    work = sum(abs(stop - start) + 1 for _, _, start, stop, _ in paths)
    done = 0
    with tempfile.TemporaryDirectory(prefix="sam-masks-", dir=out) as staging:
        for obj, points, start, stop, emit_start in paths:
            def emit(index, mask):
                nonlocal done
                done += 1
                # Both directions start on the same prompt. Publish that frame once.
                duplicate = index == start and not emit_start
                if not duplicate and (mode == "propagate" or index == frame):
                    path = Path(staging, f"{index}.json")
                    with path.open("a") as stream:
                        stream.write("," if stream.tell() else "{")
                        stream.write(json.dumps(obj) + ":")
                        stream.write(json.dumps(encode_mask(mask), separators=(",", ":")))
                direction = "backward" if stop < start else "forward"
                message = "Previewing" if mode == "preview" else f"Tracking {direction} from frame {start + 1} ·"
                report(done / work, f"{message} frame {index + 1} of {count}")

            _track_path(predictor, stage_frame, points, start, stop, manifest, window, emit, scratch=staging)

        destination = out / "masks.json"
        mask_dir = out / "masks"
        mask_dir.mkdir(exist_ok=True)
        partial = out / "masks.json.part"
        selected = [frame] if mode == "preview" else range(first_frame, last_frame + 1)
        with partial.open("wb") as stream:
            stream.write(b"{")
            for i, index in enumerate(selected):
                if i:
                    stream.write(b",")
                stream.write(f'"{index}":'.encode())
                sidecar = Path(staging, f"{index}.json")
                with sidecar.open("ab") as final:
                    final.write(b"}")
                with sidecar.open("rb") as source:
                    shutil.copyfileobj(source, stream)
                sidecar.replace(mask_dir / sidecar.name)
            stream.write(b"}")
        partial.replace(destination)


def track(media: Path, annotation: dict, mode: str, frame: int, out: Path, report: Progress) -> dict:
    manifest = json.loads((media / "manifest.json").read_text())

    def stage_frame(index: int, destination: Path) -> None:
        destination.symlink_to((media / "frames" / f"{index:06}.jpg").resolve())

    return track_indexed(manifest, stage_frame, annotation, mode, frame, out, report)


def track_indexed(
    manifest: dict, stage_frame: Callable[[int, Path], None], annotation: dict,
    mode: str, frame: int, out: Path, report: Progress,
) -> dict:
    import torch

    count = len(manifest["frames"])
    if mode not in {"preview", "propagate"} or not 0 <= frame < count:
        raise ValueError("Unknown tracking mode or invalid frame.")
    grouped = _group_prompts(annotation, count)
    first_frame, last_frame = annotation.get("frame_range", (0, count - 1))
    if not 0 <= first_frame <= frame <= last_frame < count or any(
        not first_frame <= index <= last_frame for points in grouped.values() for index in points
    ):
        raise ValueError("SAM prompts and target frame must belong to the selected interval.")
    window = max(2, min(96, int(os.getenv("STUDIO_SAM2_WINDOW", "48"))))
    device = _device()
    out.mkdir(parents=True, exist_ok=True)

    report(0, "Loading SAM 2.1 Tiny")
    def run(target):
        with torch.inference_mode():
            predictor = _load_predictor(target)
            _track(predictor, stage_frame, grouped, mode, frame, manifest, window, out, report, (first_frame, last_frame))
    fallback = False
    try:
        run(device)
    except (RuntimeError, NotImplementedError) as exc:
        if device == "cpu" or not any(k in str(exc).lower() for k in ("mps", "metal", "cuda", "out of memory")):
            raise
        device = "cpu"
        report(0, "Continuing SAM 2 tracking on CPU")
        fallback = True
    if fallback:
        run(device)
    return {"device": device, "frame_count": last_frame - first_frame + 1 if mode == "propagate" else 1, "mode": mode}
