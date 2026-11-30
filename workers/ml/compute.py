"""Dispatch one isolated ML compute attempt."""

import json

from shared import store as s


def execute(spec, out, report):
    step, params = spec["step"], spec["params"]
    if step == "analysis":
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
        from .fish import detect_tracks

        media = s.artifact(params["media"])
        settings = params["settings"]
        if step == "fish_search":
            settings = {**settings, "analysis_step": "search"}
            if params.get("checkpoint"):
                settings["checkpoint"] = str(s.artifact(params["checkpoint"]))
        detections = detect_tracks(media, out, settings, report)
        if step == "fish_detect":
            from control.fish_builder import make_thumbnails

            make_thumbnails(media, out, detections["tracks"])
        return {"tracks": len(detections["tracks"]), "sampled_frames": detections["sampled_frames"]}
    if step == "fish_identify":
        from .fish import identify_tracks

        selections = s.read_json(params["selection_key"])
        tracks = [
            {**track, "selected": selections[track["id"]]}
            for track in s.read_json(params["tracks_key"])["tracks"]
            if selections.get(track["id"])
        ]
        result = identify_tracks(s.artifact(params["media"]), tracks, out, params["settings"], report)
        if params["previous_species_key"]:
            previous = s.read_json(params["previous_species_key"])
            result["tracks"].extend(track for track in previous["tracks"] if track["id"] not in selections)
            result["previous_species_key"] = params["previous_species_key"]
            (out / "species.json").write_text(json.dumps(result, allow_nan=False))
        return {"tracks": len(result["tracks"])}
    if step == "fish_identify_track":
        from .fish import identify_tracks

        identify_tracks(
            s.artifact(params["media"]), [s.read_json(params["track_key"])], out, params["settings"], report
        )
        return {"tracks": 1}
    if step == "fish_sam":
        from . import fish_sam

        return fish_sam.compute(params, out, report)
    if step == "track":
        from .tracking import track

        return track(
            s.artifact(params["media"]),
            s.read_json(params["document"]),
            params["mode"],
            params["frame"],
            out,
            report,
        )
    if step == "train":
        from .training import train_detector

        return train_detector(
            s.artifact(spec["previous"]), str(s.artifact(params["checkpoint"])), params["epochs"], out, report
        )
    raise ValueError(f"Unknown ML compute step {step}")
