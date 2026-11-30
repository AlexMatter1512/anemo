"""Fine-tune a detector on an exported, indexed dataset."""

import json
import math
import os
import shutil
from pathlib import Path

from cpu.media import Progress

from .detection import _device, _load_model


def train_detector(dataset: Path, checkpoint: str, epochs: int, out: Path, report: Progress) -> dict:
    if not isinstance(epochs, int) or epochs < 1:
        raise ValueError("Training needs at least one epoch.")
    manifest = json.loads((dataset / "manifest.json").read_text())
    out.mkdir(parents=True, exist_ok=True)
    device = _device()
    report(0, "Loading starting detector")

    def run(target):
        model = _load_model(checkpoint)
        model.add_callback("on_train_epoch_end", lambda trainer: report(
            (trainer.epoch + 1) / epochs, f"Completed epoch {trainer.epoch + 1} of {epochs}",
        ))
        results = model.train(
            data=str((dataset / "data.yaml").resolve()), epochs=epochs, device=target, workers=0,
            batch=int(os.getenv("STUDIO_YOLO_BATCH", "2")), imgsz=int(os.getenv("STUDIO_YOLO_IMGSZ", "640")),
            project=str(out.resolve()), name="training", exist_ok=True, plots=False, verbose=False,
            seed=0, amp=False,
        )
        best = Path(model.trainer.best)
        if not best.is_file():
            raise RuntimeError("Training finished without a best checkpoint.")
        shutil.copyfile(best, out / "best.pt")
        return {k: float(v) for k, v in results.results_dict.items() if math.isfinite(float(v))}

    try:
        metrics = run(device)
    except (RuntimeError, NotImplementedError) as exc:
        if device == "cpu" or not any(k in str(exc).lower() for k in ("mps", "metal", "cuda", "out of memory")):
            raise
        device = "cpu"
        report(0, "Restarting training on CPU")
        metrics = None
    if metrics is None:
        metrics = run(device)
    return {"device": device, "epochs": epochs, "metrics": metrics, "names": manifest["names"],
            "class_ids": manifest["class_ids"], "datasets": manifest["datasets"], "validation": manifest["validation"]}
