from temporalio import activity


@activity.defn
async def cpu_worker_ready() -> str:
    """Confirm the CPU worker can execute an activity on its queue."""
    return "ok"
