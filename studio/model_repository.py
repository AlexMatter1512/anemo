"""Register validated detectors and resolve project-scoped checkpoint downloads."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from model_catalog import BUILTIN_MODELS
from project_repository import ProjectProblem, database


@dataclass(frozen=True, slots=True)
class DownloadModel:
    key: str
    filename: str
    factory: bool = False


def register_import(project_id: str, model_id: str, name: str, key: str, classes: list[str]) -> dict:
    created_at = datetime.now(UTC).isoformat()
    with database(write=True) as db:
        db.execute(
            """
            INSERT INTO models (id, project_id, name, checkpoint, classes, parent_model_id, dataset_ids, metrics, created_at)
            VALUES (%s, %s, %s, %s, %s, NULL, '[]', '{}', %s)
            """,
            (model_id, project_id, name, key, json.dumps(classes), created_at),
        )
    return {
        "id": model_id,
        "name": name,
        "classes": classes,
        "origin": "imported",
        "group": "custom",
        "format": "pt",
        "created_at": created_at,
    }


def checkpoint_referenced(key: str) -> bool:
    # Wait for the registering transaction to settle before compensating an uncertain COMMIT.
    with database(write=True) as db:
        return db.execute("SELECT 1 FROM models WHERE checkpoint=%s LIMIT 1", (key,)).fetchone() is not None


def resolve_download(project_id: str, model_id: str) -> DownloadModel:
    with database() as db:
        if db.execute("SELECT 1 FROM projects WHERE id=%s", (project_id,)).fetchone() is None:
            raise ProjectProblem(404, "Project does not exist.")
        factory = next((model for model in BUILTIN_MODELS if model["id"] == model_id), None)
        if factory is not None:
            filename = f"{model_id}.{factory['format']}"
            return DownloadModel(f"models/{filename}", filename, factory=True)
        row = db.execute(
            "SELECT name, checkpoint FROM models WHERE id=%s AND project_id=%s", (model_id, project_id),
        ).fetchone()
    if row is None:
        raise ProjectProblem(404, "Model does not exist in this project.")
    if not row["checkpoint"]:
        raise ProjectProblem(404, "This model's checkpoint does not exist.")
    name = "".join(c if c.isalnum() or c in "-_." else "-" for c in (row["name"] or "")).strip(".-") or "detector"
    return DownloadModel(row["checkpoint"], f"{name}.pt")
