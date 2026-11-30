# Worker readiness workflow

The control and CPU readiness checks exercise task delivery and return `ok`. `temporal workflow execute` and `temporal activity execute` wait for the corresponding result.

```mermaid
sequenceDiagram
    participant CLI as Temporal CLI
    participant Temporal as Temporal server
    participant Control as Control worker
    participant CPU as CPU worker

    alt Control readiness workflow
        CLI->>Temporal: Execute ControlWorkerReady on studio-control
        Temporal-->>Control: Deliver the workflow task
        Control->>Temporal: Complete the workflow with ok
        Temporal-->>CLI: Return ok
    else CPU readiness activity
        CLI->>Temporal: Execute standalone cpu_worker_ready on studio-cpu
        Temporal-->>CPU: Deliver the activity task
        CPU->>Temporal: Complete the activity with ok
        Temporal-->>CLI: Return ok
    end
```

The [video probe](video-probe-workflow.md) exercises both workers with a stored video.
