# Fish dataset workflow

A fish dataset build starts with a ready video and its indexed frames. The browser creates guided builds. The API also supports automatic builds.

Each queued job follows the same dispatch as [video upload](video-upload-workflow.md). The component that queues the job first commits it in PostgreSQL. The API dispatcher starts `StudioJob` on `studio-control`, and the workflow schedules `compute` on the queue shown below. A `publish` activity on `studio-control` records the output key for the active job generation. Artifacts live in private Azure Blob Storage. Compute jobs use temporary workspaces to produce files for upload. Route suffixes below use `/api/fish-builds/{bid}`.

## Guided motion and search

Motion analysis is optional. The reviewer can search a ranked motion interval, an inclusive frame range, or the entire video. Additional searches add observations to the same draft.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Temporal as Temporal server
    participant Control as Control worker
    participant CPU as CPU worker
    participant ML as ML worker
    participant Blob as Azure Blob Storage

    Browser->>API: POST /api/videos/{vid}/fish-builds with name and workflow = guided
    API->>Blob: Write the initial empty track geometry
    API->>DB: Create the draft in crop_review with motion pending
    alt Measure motion
        Browser->>API: POST /motion with the current revision
        API->>DB: Commit the fish_motion job
        Temporal-->>CPU: Deliver compute on studio-cpu
        CPU->>Blob: Read indexed video and upload timeline.json, intervals.json, and summary.json
        CPU->>Temporal: Return the attempt key
        Temporal-->>Control: Deliver publish on studio-control
        Control->>DB: Save the motion key and return to crop_review
    else Skip motion
        Browser->>API: POST /motion with the current revision and skip = true
        API->>DB: Record the skipped motion step
    end
    Browser->>API: POST /detect with revision, scope, and detector selection
    API->>DB: Commit the fish_search job with the resolved frame range
    Temporal-->>ML: Deliver compute on studio-ml
    ML->>Blob: Read indexed frames and upload timeline.json, tracks.json, and summary.json
    ML->>Temporal: Return the attempt key
    Temporal-->>Control: Deliver publish on studio-control
    Control->>Blob: Read detections and save geometry after deduplicating repeated observations
    Control->>DB: Save the geometry key and record the search
    Browser->>API: GET /api/fish-builds/{bid} and GET /timeline
    API-->>Browser: Show search coverage and tracks for review
```

## Inspect the timeline

The timeline reads the video's exact frame timestamps and the build's motion and detection evidence. While dragging, the plot marker follows the slider and boxes stay aligned with the decoded picture. Releasing the slider loads the exact indexed frame. The raw area and log scale controls start checked and clear after a completed detection pass. They remain editable.

```mermaid
sequenceDiagram
    participant Browser
    participant API as FastAPI
    participant Blob as Azure Blob Storage

    Browser->>API: GET /timeline and GET /api/videos/{vid}/manifest
    API->>Blob: Read analysis artifacts and indexed timestamps
    API-->>Browser: Return the timeline and manifest
    opt The MP4 preview seek needs more bytes
        Browser->>API: GET /api/videos/{vid}/preview with Range
        API->>Blob: Read the requested preview.mp4 bytes
        API-->>Browser: Stream the preview bytes
    end
    Note over Browser: On release, keep the current picture visible while loading the exact frame
    par Exact image
        Browser->>API: GET /api/videos/{vid}/frames/{index}
        API->>Blob: Read the indexed JPEG
        API-->>Browser: Return the exact frame image
    and Exact evidence
        Browser->>API: GET /timeline/frames/{index}
        API->>Blob: Read timestamps and stored track geometry
        API-->>Browser: Return exact detection and SAM boxes
    end
```

## Add a fish with SAM 2

Manual tracking defaults to the first ranked interval when motion intervals are available. The reviewer places include and exclude points on the indexed picture, then can preview one mask or propagate the prompts through the resolved range. Adding a fish to the draft requires a completed propagation with at least one box.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Temporal as Temporal server
    participant Control as Control worker
    participant ML as ML worker
    participant Blob as Azure Blob Storage

    Browser->>API: POST /sam with revision, frame, prompts, mode, and range
    API->>DB: Read the current build revision and video metadata
    API->>Blob: Write the prompt snapshot
    API->>DB: Recheck the revision and source
    API->>DB: Commit the fish_sam job with the prompt document key
    API-->>Browser: Return the queued job (202 Accepted)
    Temporal-->>ML: Deliver compute on studio-ml
    ML->>Blob: Read prompts and indexed frames and upload masks, boxes.json, and summary.json
    ML->>Temporal: Return the attempt key
    Temporal-->>Control: Deliver publish on studio-control
    Control->>DB: Mark the SAM job completed and save the output key
    Browser->>API: GET /sam/{jid}/frames/{index}
    API->>Blob: Read the result summary and frame mask
    API-->>Browser: Return the frame mask for inspection
    opt Add the propagated fish
        Browser->>API: POST /sam/{jid}/add with revision and optional species
        API->>Blob: Write new track geometry from the propagated boxes
        API->>DB: Recheck the revision and result key and save the track
        API-->>Browser: Return the updated draft in crop_review
    end
```

## Automatic detection and batch identification

An API client can run motion measurement and fish detection together on the ML worker. The automatic path can accept suggested crops or pause for crop review. Batch identification preserves prior predictions for unchanged tracks when only part of the selection is updated.

```mermaid
sequenceDiagram
    autonumber
    participant Client as API client
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Temporal as Temporal server
    participant Control as Control worker
    participant ML as ML worker
    participant Blob as Azure Blob Storage

    Client->>API: POST /api/videos/{vid}/fish-builds with name and workflow = automatic
    API->>DB: Create the build and commit the fish_detect job
    Temporal-->>ML: Deliver compute on studio-ml
    ML->>Blob: Read indexed frames and upload tracks.json, the timeline, and crop thumbnails
    ML->>Temporal: Return the attempt key
    Temporal-->>Control: Deliver publish on studio-control
    alt Fish tracks found
        Control->>DB: Record the key for tracks.json and its proposed crops
        alt Reviewer chooses crops
            Control->>DB: Enter crop_review
            Client->>API: POST /crops with revision, selected views, and discards
            API->>DB: Save crop decisions and queue fish_identify if crops need scoring
        else Accept proposed crops automatically
            Control->>DB: Save proposed crops and queue fish_identify if crops need scoring
        end
        opt fish_identify is queued
            Temporal-->>ML: Deliver compute on studio-ml
            ML->>Blob: Read crop definitions and indexed frames and upload BioCLIP species.json
            ML->>Temporal: Return the attempt key
            Temporal-->>Control: Deliver publish on studio-control
            alt Species decisions need review
                Control->>DB: Save the prediction key and enter species_review
                Client->>API: POST /species with revision and final decisions
                API->>DB: Save decisions and finish the dataset
            else Policy resolves all decisions
                Control->>DB: Save the prediction key and decisions and finish the dataset
            end
        end
    else No tracks found
        Control->>DB: Mark the build empty
    end
```

## Track evidence, review, and publication

Guided review can move observations, drop and recover source frames, merge tracks, and save manual species labels. Select tracks in the list to merge or discard them together. A merge keeps the first selected track's ID and asks for a shared species name when the tracks have conflicting saved labels. Dropped frames and discarded tracks are available in their recovery sections. Dropping an observation's frame excludes that frame across the build. Restoring a discarded track can recover its saved human label.

**Identify species automatically** lets the reviewer choose BioCLIP 2 and one to three retained crops per track. Geometry or crop changes can invalidate predictions tied to the old evidence.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Temporal as Temporal server
    participant Control as Control worker
    participant ML as ML worker
    participant Blob as Azure Blob Storage

    opt Edit frames or merge tracks
        Browser->>API: POST /track-edits with revision, action, and selection
        API->>Blob: Read the current geometry and write the edited geometry under a new key
        API->>DB: Update the build and retire obsolete identification jobs
    end
    opt Discard selected tracks
        Browser->>API: POST /track-edits with revision, action = discard, and track_ids
        API->>DB: Record the selected discards and retire their identification jobs together
        API-->>Browser: Return the updated build
    end
    opt Request species proposals
        Browser->>API: POST /identify with revision, model ID, and the selected crops by track
        API->>Blob: Write immutable selected crop inputs for new jobs
        API->>DB: Commit fish_identify_track jobs for new evidence or settings
        loop Each new track job
            Temporal-->>ML: Deliver compute on studio-ml
            ML->>Blob: Read crop definitions and indexed frames and upload the prediction in species.json
            ML->>Temporal: Return the attempt key
            Temporal-->>Control: Deliver publish on studio-control
            Control->>DB: Complete the job if its track evidence still matches
        end
    end
    opt Review a track
        Browser->>API: POST /tracks/{tid}/decision to approve, label, discard, or restore
        API->>DB: Save the review decision
    end
    Browser->>API: POST /publish with revision and the review policy
    API->>DB: Check pending jobs and resolve remaining track decisions
    API->>Blob: Write a fish-boxes-v1 snapshot with eligible frames and provenance
    API->>DB: Save the dataset record and link it to the build
    API-->>Browser: Return the updated build and dataset ID
```

Publication includes frames with a retained fish label and resolved detections. The snapshot records class IDs, frame indexes, boxes, and their provenance. If the footage cannot support a training split, publication can still succeed with the `needs_footage` status.
