# Detector analysis workflow

Analysis runs an object detector over an imported video's indexed frames so the browser can show boxes at the right playback timestamps.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant Blob as Azure Blob Storage
    participant DB as PostgreSQL
    participant Dispatcher as API dispatcher
    participant Temporal as Temporal server
    participant Control as Control worker
    participant ML as ML worker

    Browser->>API: POST /api/videos/v42/runs with model ID, confidence, and class scope
    API->>DB: Check that the video is ready and resolve the detector checkpoint keys
    API->>DB: Commit the queued analysis job with the media key and detector settings
    API-->>Browser: Return 202 Accepted with queued job JSON, including id and status

    Dispatcher->>DB: Read the pending analysis job
    Dispatcher->>Temporal: Start StudioJob on studio-control with steps = [analysis]
    Temporal-->>Control: Deliver the StudioJob workflow task from studio-control

    Control->>Temporal: Schedule compute with step = analysis on studio-ml
    Temporal-->>ML: Deliver the compute activity task from studio-ml
    ML->>Blob: Read the frame index and indexed JPEGs, and stage YOLO checkpoints into temporary scratch
    ML->>ML: Run the detector on each indexed frame and combine results when using multiple checkpoints
    ML->>Blob: Upload per-frame results.json and summary.json under the attempt key
    ML->>Temporal: Complete compute with the attempt key and Azure storage marker
    Temporal-->>Control: Deliver a workflow task to resume StudioJob

    Control->>Temporal: Schedule publish on studio-control with the output key
    Temporal-->>Control: Deliver the publish activity task from studio-control
    Control->>DB: Check that the job generation is active
    opt Active job generation
        Control->>Blob: Read the analysis summary
        Control->>DB: Recheck the generation, save the result key, and complete the job in one transaction
    end
    Control->>Temporal: Complete publish
    Temporal-->>Control: Deliver the final StudioJob workflow task
    Control->>Temporal: Complete StudioJob

    Browser->>API: GET /api/runs/r42/results after the job completes
    API->>DB: Look up the completed analysis and its result key
    API->>Blob: Read results.json under the published result key
    API-->>Browser: Return per-frame timestamps, counts, and normalized boxes
```

The ML worker uses the built-in MegaFish ONNX asset when that detector is selected. If a factory YOLO checkpoint is absent from Blob Storage, the worker can use its pinned factory weights. For a fine-tuned YOLO model, the `dataset` class scope uses its own checkpoint and the `all` scope also includes its checkpoint ancestry.
