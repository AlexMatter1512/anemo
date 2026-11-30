"""Dispatch isolated CPU work using the shared job payload."""

from pathlib import Path

from shared.store import artifact

from .media import Progress, prepare_video


def execute(spec: dict, out: Path, report: Progress) -> dict:
    step, params = spec["step"], spec["params"]
    if step == "import":
        source = artifact(params["source"])
        if not source.is_file():
            raise FileNotFoundError("The uploaded video artifact was not found.")
        return prepare_video(source, out, report)
    if step == "fish_motion":
        from .motion import analyze_motion

        return analyze_motion(artifact(params["media"]), out, params["settings"], report)
    if step == "export":
        from .datasets import export_dataset, load_dataset_sources

        sources = load_dataset_sources(params["snapshots"])
        return export_dataset(list(sources.values()), out, report)
    raise ValueError(f"Unknown CPU compute step {step}")
