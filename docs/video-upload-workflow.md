# Video upload workflow

## Upload a new video

FastAPI streams the uploaded video to private Azure Blob Storage and queues an import job in PostgreSQL. The API dispatcher starts the workflow after the transaction commits. The CPU worker indexes the video, then the control worker publishes the result.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant Blob as Private Azure Blob Storage
    participant DB as PostgreSQL
    participant Dispatcher as API dispatcher
    participant Temporal as Temporal server
    participant Control as Control worker
    participant CPU as CPU worker

    Browser->>API: POST /api/projects/p42/videos with clip.mp4
    API->>Blob: Stream the upload to uploads/{video_id}/source and compute its SHA-256
    API->>DB: Commit the processing video, blank annotation, and queued import job
    API-->>Browser: 201 Created with the video and import job ID

    Dispatcher->>DB: Read pending jobs
    DB-->>Dispatcher: Import job with its ID, generation, and source key
    Dispatcher->>Temporal: Start StudioJob on studio-control with steps = [import]
    Temporal-->>Control: Deliver the StudioJob workflow task from studio-control

    Control->>Temporal: Schedule compute with step = import on studio-cpu
    Temporal-->>CPU: Deliver the compute activity task from studio-cpu
    CPU->>Blob: Open the source as a seekable stream
    CPU->>CPU: Create the preview MP4, frame manifest, and JPEGs in temporary storage
    CPU->>Blob: Upload the artifacts under the attempt prefix and write summary.json last
    CPU->>Temporal: Complete compute with the Azure attempt key
    Note over Temporal: Record the result in the workflow history
    Temporal-->>Control: Deliver a workflow task on studio-control to resume StudioJob

    Control->>Temporal: Schedule publish on studio-control with the output key
    Temporal-->>Control: Deliver the publish activity task from studio-control
    Control->>DB: Check that the job generation is active
    Control->>Blob: Read the import summary
    Control->>DB: Recheck the generation and commit video metadata, ready status, and job completion
    Control->>Temporal: Complete publish
    Temporal-->>Control: Deliver the final StudioJob workflow task
    Control->>Temporal: Complete StudioJob
```

## Add a ready video from another project

Send the source project's `source_project_id` and its `video_id` to the destination project. The new project gets its own video ID and annotation document. Both video records reference the same source and indexed media in Azure. This request runs entirely in FastAPI and PostgreSQL, with no import job or Temporal workflow.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL

    Browser->>API: POST /api/projects/p42/videos/from-project
    API->>DB: Open the write transaction and validate the projects and ready source video
    API->>DB: Look up a destination video with the same media key
    alt Media already in the destination, including a retry
        DB-->>API: Return the existing destination video
        API-->>Browser: 200 OK with the existing video ID
    else First add to the destination project
        API->>DB: Commit a new ready video and blank annotation together
        Note over API,DB: Reuse the source key, source hash, and indexed media key
        API-->>Browser: 201 Created with the new video ID
    end
```
