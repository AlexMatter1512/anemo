"""Dispatch one isolated ML compute attempt."""

import json

from anemo_domain import azure_storage
from anemo_domain import store as s
from cpu.indexed_media import open_indexed_media


def _stage_checkpoint(key, destination, container):
    from .assets import builtin_checkpoint

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        azure_storage.download_file(key, destination, container=container)
        return str(destination)
    except FileNotFoundError:
        fallback = builtin_checkpoint(key)
        if fallback is None:
            raise
        return str(fallback)


def _analyze_azure(params, out, report, *, connection):
    import cv2
    import numpy as np

    from .detection import analyze_indexed_frames

    media_key = params["media"]
    selected = params["checkpoint"]
    ancestors = params.get("ancestor_checkpoints", [])
    with azure_storage.artifact_container(connection=connection) as container:
        def load_frames():
            return json.loads(azure_storage.read_bytes(f"{media_key}/manifest.json", container=container))["frames"]

        def read_frame(index):
            data = azure_storage.read_bytes(f"{media_key}/frames/{index:06d}.jpg", container=container)
            pixels = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR) if data else None
            if pixels is None:
                raise ValueError(f"Could not decode indexed frame {index}.")
            return pixels

        checkpoints = {}
        for key in dict.fromkeys([selected, *ancestors]):
            if key is None:
                continue
            checkpoints[key] = _stage_checkpoint(key, out / "checkpoints" / f"{len(checkpoints)}.pt", container)

        return analyze_indexed_frames(
            load_frames, read_frame, checkpoints.get(selected), params["confidence"], out, report,
            ancestor_checkpoints=[checkpoints[key] for key in ancestors],
        )


def execute(spec, out, report):
    step, params = spec["step"], spec["params"]
    if step == "analysis":
        connection = azure_storage.connection_string()
        if connection:
            return _analyze_azure(params, out, report, connection=connection)

        from .detection import analyze_video

        return analyze_video(
            s.artifact(params["media"]),
            str(s.artifact(params["checkpoint"])) if params["checkpoint"] else None,
            params["confidence"],
            out,
            report,
            ancestor_checkpoints=[str(s.artifact(key)) for key in params.get("ancestor_checkpoints", [])],
        )
    if step in {"fish_detect", "fish_search"}:
        from .fish import detect_tracks, make_thumbnails
        from anemo_domain.fish_builder import thumbnail_path

        settings = params["settings"]
        if step == "fish_search":
            settings = {**settings, "analysis_step": "search"}
        if checkpoint := params.get("checkpoint"):
            connection = azure_storage.connection_string()
            if connection:
                with azure_storage.artifact_container(connection=connection) as container:
                    settings["checkpoint"] = _stage_checkpoint(checkpoint, out / "weights" / "model.pt", container)
            else:
                settings["checkpoint"] = str(s.artifact(checkpoint))
        with open_indexed_media(params["media"]) as media:
            detections = detect_tracks(media, out, settings, report)
            if step == "fish_detect":
                make_thumbnails(media, out, detections["tracks"], thumbnail_path=thumbnail_path)
        return {"tracks": len(detections["tracks"]), "sampled_frames": detections["sampled_frames"]}
    if step == "fish_identify":
        from .fish import identify_tracks

        selections = s.read_json(params["selection_key"])
        tracks = [
            {**track, "selected": selections[track["id"]]}
            for track in s.read_json(params["tracks_key"])["tracks"]
            if selections.get(track["id"])
        ]
        with open_indexed_media(params["media"]) as media:
            result = identify_tracks(media, tracks, out, params["settings"], report)
        if params["previous_species_key"]:
            previous = s.read_json(params["previous_species_key"])
            result["tracks"].extend(track for track in previous["tracks"] if track["id"] not in selections)
            result["previous_species_key"] = params["previous_species_key"]
            (out / "species.json").write_text(json.dumps(result, allow_nan=False))
        return {"tracks": len(result["tracks"])}
    if step == "fish_identify_track":
        from .fish import identify_tracks

        with open_indexed_media(params["media"]) as media:
            identify_tracks(media, [s.read_json(params["track_key"])], out, params["settings"], report)
        return {"tracks": 1}
    if step == "fish_sam":
        from . import fish_sam

        return fish_sam.compute(params, out, report)
    if step == "track":
        from .tracking import track, track_indexed

        connection = azure_storage.connection_string()
        if connection:
            media_key = params["media"]
            with azure_storage.artifact_container(connection=connection) as container:
                manifest = json.loads(azure_storage.read_bytes(f"{media_key}/manifest.json", container=container))
                annotation = json.loads(azure_storage.read_bytes(params["document"], container=container))

                def stage_frame(index, destination):
                    azure_storage.download_file(f"{media_key}/frames/{index:06d}.jpg", destination, container=container)

                return track_indexed(manifest, stage_frame, annotation, params["mode"], params["frame"], out, report)

        return track(
            s.artifact(params["media"]),
            s.read_json(params["document"]),
            params["mode"],
            params["frame"],
            out,
            report,
        )
    if step == "train":
        connection = azure_storage.connection_string()
        if connection:
            from .azure_training import train_azure

            return train_azure(spec["previous"], params["checkpoint"], params["epochs"], out, report, connection=connection)

        from .training import train_detector

        return train_detector(
            s.artifact(spec["previous"]), str(s.artifact(params["checkpoint"])), params["epochs"], out, report
        )
    raise ValueError(f"Unknown ML compute step {step}")
