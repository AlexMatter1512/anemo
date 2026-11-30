"""Dispatch isolated CPU work using the shared job payload."""

from pathlib import Path

from anemo_domain.azure_storage import connection_string, open_blob
from anemo_domain.store import artifact

from .media import Progress, prepare_video


def execute(spec: dict, out: Path, report: Progress) -> dict:
    step, params = spec["step"], spec["params"]
    if step == "import":
        source_key = params["source"]
        connection = connection_string()
        if connection:
            with open_blob(source_key, connection=connection) as source:
                return prepare_video(source, out, report)
        source = artifact(source_key)
        if not source.is_file():
            raise FileNotFoundError("The uploaded video artifact was not found.")
        return prepare_video(source, out, report)
    if step == "fish_motion":
        from .indexed_media import open_indexed_media
        from .motion import analyze_motion

        with open_indexed_media(params["media"]) as media:
            return analyze_motion(media, out, params["settings"], report)
    if step == "export":
        from .datasets import export_azure_dataset, export_dataset, load_dataset_sources

        connection = connection_string()
        if connection:
            return export_azure_dataset(params["snapshots"], out, report, connection=connection)
        sources = load_dataset_sources(params["snapshots"])
        return export_dataset(list(sources.values()), out, report)
    raise ValueError(f"Unknown CPU compute step {step}")
