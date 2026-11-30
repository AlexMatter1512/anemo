"""Delegate checkpoint preparation to the ML worker."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn
class InspectModelCheckpoint:
    @workflow.run
    async def run(self, key: str) -> list[str]:
        return await workflow.execute_activity(
            "inspect_model_checkpoint",
            key,
            task_queue="studio-ml",
            start_to_close_timeout=timedelta(seconds=130),
            schedule_to_close_timeout=timedelta(seconds=150),
            retry_policy=RetryPolicy(maximum_attempts=1),
            cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            result_type=list[str],
        )


@workflow.defn
class PrepareFactoryModel:
    @workflow.run
    async def run(self, model_id: str) -> str:
        return await workflow.execute_activity(
            "prepare_factory_model",
            model_id,
            task_queue="studio-ml",
            start_to_close_timeout=timedelta(seconds=130),
            schedule_to_close_timeout=timedelta(seconds=150),
            retry_policy=RetryPolicy(maximum_attempts=1),
            cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
            result_type=str,
        )
