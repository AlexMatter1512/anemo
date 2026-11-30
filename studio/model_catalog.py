"""Select the default analysis scope for a detector."""

from anemo_domain.store import BUILTIN_IDS, BUILTINS as BUILTIN_MODELS, MEGAFISH_ID


def default_analysis_scope(model_id: str) -> str:
    return "all" if model_id in BUILTIN_IDS else "dataset"
