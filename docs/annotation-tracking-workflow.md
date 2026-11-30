# Annotation tracking workflow

FastAPI saves video annotation revisions and queues SAM 2 jobs. A preview produces masks for one frame. Propagation tracks the objects across the full video. For manual tracking within a fish dataset build, see [Fish dataset workflow](fish-dataset-workflow.md).

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Blob as Azure Blob Storage
    participant Dispatcher as API dispatcher
    participant Temporal as Temporal server
    participant Control as Control worker
    participant ML as ML worker

    Browser->>API: PUT /api/videos/{vid}/annotation with revision, objects, prompts, and reviews
    API->>DB: Check the revision and save the edits
    Browser->>API: POST /api/videos/{vid}/track with revision, mode, and frame
    API->>DB: Load the ready video and matching annotation revision
    API->>API: Validate the requested frame and prompts
    API->>Blob: Save an immutable annotation snapshot
    API->>DB: Recheck the revision and media, then commit the queued job and set it as active
    API-->>Browser: Return 202 Accepted with queued job JSON, including id and status
    Dispatcher->>DB: Read the committed job
    Dispatcher->>Temporal: Start StudioJob on studio-control with steps = [track]
    Temporal-->>Control: Deliver a workflow task
    Control->>Temporal: Schedule compute with step = track on studio-ml
    Temporal-->>ML: Deliver the compute activity task
    ML->>Blob: Read the annotation snapshot and frame index, then stage JPEG windows into scratch
    ML->>ML: Generate SAM 2 masks in temporary scratch for the preview frame or full video
    ML->>Blob: Upload masks.json, per-frame masks, and summary.json under the attempt key
    ML->>Temporal: Complete compute with the attempt key and Azure storage marker
    Temporal-->>Control: Resume StudioJob with the result
    Control->>Temporal: Schedule publish on studio-control
    Temporal-->>Control: Deliver the publish activity task
    Control->>DB: Check that the job generation is active
    opt Active job generation
        Control->>Blob: Read the attempt summary
        Control->>DB: Recheck the generation, annotation revision, and active tracking job in a write transaction
        alt Generation, revision, and active tracking job match
            Control->>DB: Complete the job and update the mask key when needed
            Note over Control,DB: A preview preserves masks already propagated for this revision
        else Only the active annotation or tracking job changed
            Control->>DB: Mark the tracking job cancelled
        end
    end
    Note over Control,DB: Inactive or stale job generations skip publication
    Control->>Temporal: Complete publish
    Browser->>API: GET /api/videos/{vid}/masks/{index}
    API->>DB: Look up the current mask key
    opt A mask key exists
        API->>Blob: Read the per-frame mask, with masks.json as a fallback
    end
    API-->>Browser: Return the frame masks for the current annotation as JSON
```

The current propagated masks can be frozen into a [dataset snapshot](dataset-publishing-workflow.md) after review.
