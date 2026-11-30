# Model import workflow

FastAPI stages an uploaded YOLO checkpoint in private Azure Blob Storage and waits for Temporal to validate it. The ML worker runs the validation in a short-lived process with weights-only loading.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Blob as Azure Blob Storage
    participant Temporal as Temporal server
    participant Control as Control worker
    participant ML as ML worker

    Browser->>API: POST /api/projects/{pid}/models/import with a .pt file and optional name
    API->>DB: Confirm the project exists
    API->>Blob: Save models/imports/{model_id}/weights.pt under a fresh model ID
    API->>Temporal: Start InspectModelCheckpoint on studio-control and wait for its result
    Temporal-->>Control: Deliver the inspection workflow task
    Control->>Temporal: Schedule inspect_model_checkpoint on studio-ml
    Temporal-->>ML: Deliver the inspection activity task
    ML->>Blob: Download the checkpoint into temporary scratch
    ML->>ML: Run ml.model_inspection, validate the class map, and run a CPU test prediction
    alt Checkpoint validates
        ML->>ML: Read class names from the scratch summary.json
        ML->>Temporal: Complete inspection with the class names
        Temporal-->>Control: Resume the inspection workflow
        Control->>Temporal: Complete InspectModelCheckpoint with the class names
        Temporal-->>API: Return class names to the waiting request
        API->>DB: Register the imported model with its checkpoint key and classes
    else Checkpoint inspection fails
        Temporal-->>API: Report the workflow failure
    end
    alt Registration succeeds
        API-->>Browser: Return 201 Created with imported model JSON, including id and classes
    else Import fails after staging
        API->>DB: Check whether a model references the staged checkpoint
        opt Database confirms the checkpoint is unreferenced
            API->>Blob: Attempt to delete the staged checkpoint
        end
        API-->>Browser: Return an error
    end
```

A checkpoint validation error or an inspector subprocess timeout returns `422`. An unavailable checkpoint worker or failed registration returns `503`.
