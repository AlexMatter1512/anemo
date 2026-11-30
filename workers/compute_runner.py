"""Subprocess entry point for one CPU or ML attempt."""

import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from anemo_domain import azure_storage, store
from task_logging import configure_logging

START_MESSAGES = {
    "analysis": "Loading detector",
    "track": "Loading SAM 2",
    "fish_sam": "Preparing SAM 2 fish tracking",
    "train": "Starting training",
    "import": "Indexing video",
    "export": "Preparing training data",
    "fish_detect": "Finding fish tracks",
    "fish_search": "Searching selected footage for fish",
    "fish_motion": "Measuring motion",
    "fish_identify": "Identifying fish crops",
    "fish_identify_track": "Identifying fish track",
}
AZURE_OUTPUTS = {
    "import": ("Uploading video artifacts", azure_storage.upload_import),
    "analysis": ("Publishing analysis results", azure_storage.upload_analysis),
    "track": ("Publishing tracking masks", azure_storage.upload_track),
    "fish_motion": ("Publishing motion analysis", azure_storage.upload_motion),
    "fish_detect": ("Publishing fish observations", azure_storage.upload_fish_tracks),
    "fish_search": ("Publishing fish observations", azure_storage.upload_fish_tracks),
    "fish_identify": ("Publishing species proposals", azure_storage.upload_species),
    "fish_identify_track": ("Publishing species proposals", azure_storage.upload_species),
    "fish_sam": ("Publishing fish masks", azure_storage.upload_fish_sam),
    "export": ("Publishing training data", azure_storage.upload_dataset_export),
    "train": ("Publishing trained checkpoint", azure_storage.upload_training),
}


def _watch_worker(pid: int) -> None:
    # A hard worker exit bypasses normal activity cancellation.
    while os.getppid() == pid:
        time.sleep(1)
    os.killpg(os.getpid(), signal.SIGKILL)


def run(role: str, request: Path) -> int:
    spec = json.loads(request.read_text())
    step, key, base = spec["step"], spec["key"], spec["base"]
    connection = azure_storage.compute_connection(role, step)
    if step in {"analysis", "train", "fish_search"}:
        os.environ["ULTRALYTICS_SAFE_LOAD"] = "true"
        os.environ["TORCH_FORCE_WEIGHTS_ONLY_LOAD"] = "1"

    threading.Thread(target=_watch_worker, args=(spec["worker_pid"],), daemon=True).start()
    last_report = 0.0

    def report(progress: float, message: str) -> None:
        nonlocal last_report
        now = time.monotonic()
        if now - last_report < 0.35 and progress < 1:
            return
        last_report = now
        finished_step = progress == 1
        if step == "export":
            progress *= 0.1
        elif step == "train":
            progress = 0.1 + 0.9 * progress
        progress_key = f"{base}/progress.json"
        if connection:
            message = AZURE_OUTPUTS[step][0] if finished_step else message
            azure_storage.write_json(
                progress_key,
                {"progress": 0.9 * progress, "message": message, "status": "running", "step": step,
                 "attempt_key": key},
                connection=connection,
                overwrite=True,
            )
            live_timeline = request.parent / "timeline.json"
            if step in {"fish_motion", "fish_detect", "fish_search"} and live_timeline.is_file():
                azure_storage.write_json(
                    f"{key}/live-timeline.json", json.loads(live_timeline.read_text()),
                    connection=connection, overwrite=True,
                )
        else:
            store.write_json(progress_key, {"progress": progress, "message": message, "status": "running", "step": step})

    try:
        report(0, START_MESSAGES.get(step, "Starting computation"))
        if role == "cpu":
            from cpu.compute import execute
        else:
            from ml.compute import execute

        summary = execute(spec, request.parent, report)
        if connection:
            publish = AZURE_OUTPUTS[step][1]
            publish(request.parent, key, summary, connection=connection)
        else:
            store.write_json(f"{key}/summary.json", summary)
        if step == "export":
            progress = {"progress": 0.1, "message": "Dataset ready · waiting for ML worker", "status": "queued"}
            progress_key = f"{base}/progress.json"
            if connection:
                azure_storage.write_json(progress_key, progress, connection=connection, overwrite=True)
            else:
                store.write_json(progress_key, progress)
    except Exception as exc:
        (request.parent / "failure.json").write_text(
            json.dumps({
                "message": str(exc) or type(exc).__name__,
                "permanent": isinstance(exc, (ValueError, FileNotFoundError)),
            }),
        )
        logging.getLogger(__name__).exception("Compute failed step=%s", step)
        return 1
    return 0


if __name__ == "__main__":
    configure_logging()
    sys.exit(run(sys.argv[1], Path(sys.argv[2])))
