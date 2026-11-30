# Model training workflow

Training uses a YOLO `.pt` checkpoint and one or more published dataset versions from the project.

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
    participant CPU as CPU worker
    participant ML as ML worker

    Browser->>API: POST /api/projects/p42/train with model ID, dataset IDs, name, and epochs
    API->>DB: Resolve the starting checkpoint and dataset snapshot keys
    API->>DB: Commit the queued train job with the resolved keys
    API-->>Browser: Return 202 Accepted with queued job JSON, including id and status

    Dispatcher->>DB: Read the pending train job
    Dispatcher->>Temporal: Start StudioJob on studio-control with steps = [export, train]
    Temporal-->>Control: Deliver the StudioJob workflow task from studio-control

    Control->>Temporal: Schedule compute with step = export on studio-cpu
    Temporal-->>CPU: Deliver the compute activity task from studio-cpu
    CPU->>Blob: Read frozen dataset snapshots, reviewed labels, and selected indexed JPEGs
    CPU->>CPU: Prepare training and validation files in temporary scratch
    CPU->>Blob: Upload images, labels, data.yaml, manifest.json, files.json, and summary.json under the export attempt key
    CPU->>Temporal: Complete compute with the export attempt key and Azure storage marker
    Temporal-->>Control: Resume StudioJob with the export result

    Control->>Temporal: Schedule compute with step = train on studio-ml, passing the export key as previous
    Temporal-->>ML: Deliver the compute activity task from studio-ml
    ML->>Blob: Read files.json and stage the export and starting checkpoint into temporary scratch
    ML->>ML: Fine-tune the detector for the requested number of epochs
    ML->>Blob: Upload best.pt and summary.json with class names and metrics under the training attempt key
    ML->>Temporal: Complete compute with the training attempt key and Azure storage marker
    Temporal-->>Control: Resume StudioJob with the training result

    Control->>Temporal: Schedule publish on studio-control with the training output key
    Temporal-->>Control: Deliver the publish activity task from studio-control
    Control->>DB: Check that the job generation is active
    opt Active job generation
        Control->>Blob: Read the training summary
        Control->>DB: Recheck the generation, register the model, and complete the job in one transaction
    end
    Control->>Temporal: Complete publish
    Temporal-->>Control: Deliver the final StudioJob workflow task
    Control->>Temporal: Complete StudioJob

    Browser->>API: GET /api/projects/p42 after training completes
    API->>DB: Load the project and its model catalog
    API->>Blob: Read the trained model summary for validation details
    API-->>Browser: Return the new detector alongside the project's other models
```

The browser can poll `GET /api/jobs/{jid}`. With Azure storage, export reports up to 9%, the queued handoff reports 10%, and training reports 9–90%. The completed job reports 100% after publication. If a factory YOLO checkpoint is absent from Blob Storage, the ML worker can use its pinned factory weights. The published model records its parent detector, dataset IDs, class names, and metrics for later analysis or training.
