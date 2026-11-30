"""Probe a video through a seekable Azure Blob stream in an isolated process."""

import json
import sys

from temporalio.exceptions import ApplicationError

from shared import VideoProbeResult
from anemo_domain.azure_storage import connection_string, open_blob

from .media import read_stream_metadata


def probe_blob(source_key: str, connection: str) -> VideoProbeResult:
    try:
        with open_blob(source_key, connection=connection) as source:
            streams = read_stream_metadata(source)
    except FileNotFoundError:
        raise ApplicationError("Video artifact was not found in Azure Blob Storage.", non_retryable=True) from None
    except ValueError as error:
        raise ApplicationError(str(error), non_retryable=True) from None
    except OSError:
        raise ApplicationError("Could not read the Azure video artifact.") from None

    width, height = streams.width, streams.height
    if width is None or height is None or width <= 0 or height <= 0:
        raise ApplicationError("The video does not report valid dimensions.", non_retryable=True)
    return {"width": width, "height": height, "duration": streams.duration}


if __name__ == "__main__":
    try:
        result = probe_blob(sys.argv[1], connection_string() or "")
    except ApplicationError as error:
        result = {"error": error.message, "non_retryable": error.non_retryable}
    print(json.dumps(result))
