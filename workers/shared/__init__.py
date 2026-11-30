from typing import TypedDict


class VideoProbeResult(TypedDict):
    width: int
    height: int
    duration: float | None
