# Video probe workflow

`ProbeVideo` reads metadata from a stored video by source key. The caller receives the dimensions and the duration in seconds. Duration can be `null` when the video lacks usable duration metadata.

```mermaid
sequenceDiagram
    autonumber
    participant CLI as Temporal CLI
    participant Temporal as Temporal server
    participant Control as Control worker
    participant CPU as CPU worker
    participant Blob as Private Azure Blob Storage

    CLI->>Temporal: Execute ProbeVideo on studio-control with the source key
    Temporal-->>Control: Deliver a ProbeVideo workflow task
    Control->>Temporal: Schedule probe_video on studio-cpu
    Temporal-->>CPU: Deliver the probe_video activity task
    CPU->>Blob: Open the source key as a seekable adlfs stream
    CPU->>CPU: Read video metadata with PyAV
    CPU->>Temporal: Complete probe_video with width, height, and duration
    Temporal-->>Control: Resume ProbeVideo with the metadata
    Control->>Temporal: Complete ProbeVideo with the metadata
    Temporal-->>CLI: Return width, height, and duration
```

With `AZURE_STORAGE_CONNECTION_STRING` unset, the CPU activity resolves the source key in the local artifact directory and reads it with FFprobe.
