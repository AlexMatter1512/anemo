from temporalio import workflow


@workflow.defn
class ControlWorkerReady:
    """Confirm the control worker can execute a workflow on its queue."""

    @workflow.run
    async def run(self) -> str:
        return "ok"
