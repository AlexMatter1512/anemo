# Job lifecycle workflow

The Temporal workers run `StudioJob`, report progress, and publish results or failures. For a successful import, see [Video upload workflow](video-upload-workflow.md).

## Dispatch and restart recovery

When a job is queued, its row with `dispatched = 0` commits in the same transaction as the related records. The row is the API dispatcher’s durable outbox entry. Every generation has one Temporal workflow ID, `studio-<job_id>-<generation>`.

```mermaid
sequenceDiagram
    autonumber
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Dispatcher as API dispatcher
    participant Temporal as Temporal server
    participant Control as Control worker

    API->>DB: Commit related records and a queued job
    Dispatcher->>DB: Read jobs that still need dispatch
    Dispatcher->>Temporal: Start StudioJob on studio-control with the generation's workflow ID
    par Workflow delivery
        Temporal-->>Control: Deliver the workflow task when a worker polls
    and Dispatch acknowledgement
        alt Start response received
            Temporal-->>Dispatcher: Workflow started
        else Temporal accepted the start and the API restarts before recording it
            Note over DB,Dispatcher: The pending job is still in PostgreSQL
            Dispatcher->>DB: Read the pending job after restart
            Dispatcher->>Temporal: Repeat start with the same workflow ID
            Temporal-->>Dispatcher: Workflow already started
        end
        Dispatcher->>DB: Record dispatch if the job is still queued in the same generation
    end
```

Temporal keeps the workflow history across API and worker restarts. If a compute worker exits mid-attempt, Temporal can retry after the 30-second heartbeat timeout.

## Activity attempts and failure

Temporal allows up to three attempts per `compute` activity, with a two-second initial retry delay. Each attempt gets a separate artifact prefix, `jobs/<job_id>/<generation>/<step>-<attempt>-<id>/`. With Azure configured, compute uses temporary local storage and uploads the result under that prefix. Permanent errors such as an invalid compute input skip the remaining attempts. The control `publish` and `fail` activities each allow up to five attempts. A terminal `publish` error also triggers `fail`.

```mermaid
sequenceDiagram
    autonumber
    participant Control as Control worker
    participant Temporal as Temporal server
    participant Compute as CPU or ML worker
    participant DB as PostgreSQL

    Control->>Temporal: Schedule compute for the current generation
    loop Each compute attempt, up to three
        Temporal-->>Compute: Deliver the compute attempt on studio-cpu or studio-ml
        alt Compute succeeds
            Compute->>Temporal: Complete compute with the output key
        else Compute fails
            Compute->>Temporal: Report the activity error
        end
        Note over Temporal: Retry only after a retryable error or timeout with attempts remaining
    end
    alt An attempt succeeds
        Temporal-->>Control: Resume StudioJob with the output key
        Note over Control: Run the next step or publish the result
    else Compute ends in a permanent or exhausted failure
        Temporal-->>Control: Resume StudioJob with the activity error
        Control->>Temporal: Schedule fail on studio-control
        Temporal-->>Control: Deliver the fail activity
        Control->>DB: Mark the active generation failed and record the error
        Control->>Temporal: Complete fail
        Temporal-->>Control: Resume StudioJob
        Control->>Temporal: Report the workflow failure
    end
```

## Cancel and retry a job

Retry keeps the ID of a failed or cancelled job and starts a new generation. Tracking and fish build retries also check that the inputs are current and can return `409` when newer edits have superseded the job.

```mermaid
sequenceDiagram
    autonumber
    participant Browser
    participant API as FastAPI
    participant DB as PostgreSQL
    participant Dispatcher as API dispatcher
    participant Temporal as Temporal server
    participant Compute as CPU or ML worker

    Browser->>API: POST /api/jobs/j42/cancel
    API->>DB: Mark generation 1 cancelled and record studio-j42-1 for cancellation
    API-->>Browser: Return cancelled status
    opt User retries before the dispatcher sends the cancellation
        Browser->>API: POST /api/jobs/j42/retry
        API->>DB: Queue generation 2 and clear the previous result and error
        API-->>Browser: Return queued status for the same job ID
    end
    Dispatcher->>DB: Read pending cancellations and starts
    Dispatcher->>Temporal: Request cancellation of studio-j42-1
    Temporal-->>Dispatcher: Acknowledge cancellation or report the workflow missing
    Dispatcher->>DB: Remove the cancellation entry if its delivery ID still matches
    par Stop the old compute attempt
        opt A compute attempt is still running
            Temporal-->>Compute: Deliver the cancellation on heartbeat
            Compute->>Compute: Stop the subprocess and its children
            Compute->>Temporal: Finish cancelling the activity
        end
    and Start the next generation
        opt Generation 2 is queued
            Dispatcher->>Temporal: Start StudioJob as studio-j42-2
        end
    end
```

The cancellation request reaches Temporal asynchronously. If an old start races with cancellation, the dispatch acknowledgement can queue another cancellation delivery. `publish` and `fail` check the job’s generation and active status in PostgreSQL before updating it. Results affect only their active generation.

`GET /api/jobs/{job_id}` reports the saved job state and reads live progress for active jobs from `jobs/<job_id>/<generation>/progress.json` in the artifact store. In Temporal UI, an automatic retry increases the activity attempt number within one workflow ID. A manual retry creates a new workflow ID.
