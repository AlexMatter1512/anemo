# Dataset publishing workflow

FastAPI freezes reviewed annotations into an immutable snapshot in private Azure Blob Storage. The snapshot records the source, labels, and mask keys used for training. Fish datasets follow the [fish review and publication workflow](fish-dataset-workflow.md#track-evidence-review-and-publication).

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Blob as Azure Blob Storage

    Browser->>API: POST /api/videos/{vid}/datasets with name and revision
    API->>DB: Load the current annotation, classes, and video metadata
    API->>API: Require reviewed frames and current propagated masks for labeled objects
    API->>Blob: Upload datasets/{did}/snapshot.json with frozen labels and mask keys
    API->>DB: Recheck the annotation, video metadata, and classes inside the write transaction
    API->>DB: Commit a dataset record with the snapshot key and reviewed frame count
    API-->>Browser: Return the published dataset (201 Created)
```

## Merge published datasets

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Blob as Azure Blob Storage

    Browser->>API: POST /api/projects/{pid}/datasets/merge with name and dataset IDs
    API->>DB: Load the selected datasets for the project
    API->>Blob: Resolve the original snapshots through any existing merges
    API->>API: Validate labels and the train/validation split
    API->>Blob: Upload a merged-v1 snapshot referencing the original snapshot keys
    API->>DB: Recheck the selected dataset keys inside the write transaction
    API->>DB: Commit the merged dataset record
    API-->>Browser: Return the merged dataset (201 Created)
```

If the recheck fails, the API attempts to remove the unreferenced snapshot before returning the error. An uncertain commit retains the snapshot so any committed record can still use it.

The [training workflow](model-training-workflow.md) exports these snapshots into a YOLO dataset when training starts.
