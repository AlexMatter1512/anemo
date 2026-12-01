"""Route pipeline stages through Temporal and publish their results."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

from shared import VideoProbeResult

CONTROL = "studio-control"
CPU = "studio-cpu"
ML = "studio-ml"
PROVIDER = "studio-provider"

STEP_QUEUES = {
    "import": CPU,
    "export": CPU,
    "fish_motion": CPU,
    "analysis": ML,
    "fish_detect": ML,
    "fish_search": ML,
    "fish_identify": ML,
    "fish_identify_track": ML,
    "fish_identify_provider": PROVIDER,
    "fish_sam": ML,
    "track": ML,
    "train": ML,
}


@workflow.defn
class ControlWorkerReady:
    """Confirm the control worker can execute a workflow on its queue."""

    @workflow.run
    async def run(self) -> str:
        return "ok"


@workflow.defn
class ProbeVideo:
    """Send a stored video to the CPU worker for a metadata probe."""

    @workflow.run
    async def run(self, source_key: str) -> VideoProbeResult:
        return await workflow.execute_activity(
            "probe_video",
            source_key,
            task_queue=CPU,
            start_to_close_timeout=timedelta(seconds=20),
            schedule_to_close_timeout=timedelta(minutes=1),
            result_type=VideoProbeResult,
        )


@workflow.defn
class StudioJob:
    """Orchestrate one job generation and record its outcome through a control activity."""

    @workflow.run
    async def run(self, spec: dict) -> None:
        control = {
            "task_queue": CONTROL,
            "start_to_close_timeout": timedelta(seconds=60),
            "retry_policy": RetryPolicy(maximum_attempts=5),
        }
        try:
            result = None
            for step in spec["steps"]:
                queue = STEP_QUEUES.get(step)
                if queue is None:
                    raise ApplicationError(f"Unknown compute step: {step}", non_retryable=True)
                result = await workflow.execute_activity(
                    "identify_with_provider" if step == "fish_identify_provider" else "compute",
                    {**spec, "step": step, "previous": result["key"] if result else None},
                    task_queue=queue,
                    start_to_close_timeout=timedelta(days=3),
                    heartbeat_timeout=timedelta(seconds=30),
                    retry_policy=RetryPolicy(initial_interval=timedelta(seconds=2), maximum_attempts=3),
                    cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                )
            await workflow.execute_activity("publish", {**spec, "output": result}, **control)
        except Exception as error:
            cause = error
            while getattr(cause, "cause", None):
                cause = cause.cause
            await workflow.execute_activity("fail", {**spec, "error": str(cause)[:1800]}, **control)
            raise
