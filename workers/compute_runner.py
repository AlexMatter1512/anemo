"""Subprocess entry point for one CPU or ML attempt."""

import json
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from shared import store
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


def _watch_worker(pid: int) -> None:
    # A hard worker exit bypasses normal activity cancellation.
    while os.getppid() == pid:
        time.sleep(1)
    os.killpg(os.getpid(), signal.SIGKILL)


def run(role: str, request: Path) -> int:
    spec = json.loads(request.read_text())
    step, key, base = spec["step"], spec["key"], spec["base"]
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
        if step == "export":
            progress *= 0.1
        elif step == "train":
            progress = 0.1 + 0.9 * progress
        store.write_json(
            f"{base}/progress.json",
            {"progress": progress, "message": message, "status": "running", "step": step},
        )

    try:
        report(0, START_MESSAGES.get(step, "Starting computation"))
        if role == "cpu":
            from cpu.compute import execute
        else:
            from ml.compute import execute

        summary = execute(spec, store.artifact(key), report)
        store.write_json(f"{key}/summary.json", summary)
        if step == "export":
            store.write_json(
                f"{base}/progress.json",
                {"progress": 0.1, "message": "Dataset ready · waiting for ML worker", "status": "queued"},
            )
    except Exception as exc:
        store.write_json(
            f"{key}/failure.json",
            {
                "message": str(exc) or type(exc).__name__,
                "permanent": isinstance(exc, (ValueError, FileNotFoundError)),
            },
        )
        logging.getLogger(__name__).exception("Compute failed step=%s", step)
        return 1
    return 0


if __name__ == "__main__":
    configure_logging()
    sys.exit(run(sys.argv[1], Path(sys.argv[2])))
