"""Assign job steps to worker roles across Studio and Temporal."""

from datetime import timedelta


ROLE_QUEUES = {role: f"studio-{role}" for role in ("control", "cpu", "ml", "provider")}
WORKER_HEARTBEAT = timedelta(seconds=5)
HEARTBEAT_ID_PREFIX = "anemo-live-"

JOB_STEPS = {
    "import": ["import"], "analysis": ["analysis"], "track": ["track"],
    "video_motion": ["fish_motion"], "fish_motion": ["fish_motion"],
    "fish_search": ["fish_search"], "fish_sam": ["fish_sam"], "fish_detect": ["fish_detect"],
    "fish_identify": ["fish_identify"], "fish_identify_track": ["fish_identify_track"],
    "train": ["export", "train"],
}
STEP_ROLES = {
    "import": "cpu", "export": "cpu", "fish_motion": "cpu",
    "analysis": "ml", "fish_detect": "ml", "fish_search": "ml", "fish_identify": "ml",
    "fish_identify_track": "ml", "fish_sam": "ml", "track": "ml", "train": "ml",
    "fish_identify_provider": "provider",
}


def steps_for_job(kind: str, params: dict) -> list[str]:
    settings = params.get("settings") if isinstance(params, dict) else None
    if kind in {"fish_identify", "fish_identify_track"} and isinstance(settings, dict) and settings.get("identification_provider"):
        return ["fish_identify_provider"]
    return JOB_STEPS.get(kind, [])


def roles_for_job(kind: str, params: dict, step: str | None = None) -> list[str]:
    steps = steps_for_job(kind, params)
    if not steps:
        return []
    if step in steps:
        steps = steps[steps.index(step):]
    return ["control", *dict.fromkeys(STEP_ROLES[name] for name in steps)]
