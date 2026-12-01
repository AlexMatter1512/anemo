"""Discover model IDs from the configured OpenAI-compatible provider."""

import json
import logging
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from anemo_domain.store import Problem

from agent_configuration import MODEL_ID, PROVIDERS

log = logging.getLogger(__name__)
ENDPOINTS = {
    "openai": "https://api.openai.com/v1/models",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/models",
}
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
DISCOVERY_TIMEOUT = 10


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = build_opener(_NoRedirect())


def discover_models(provider: str, api_key: str) -> list[str]:
    request = Request(ENDPOINTS[provider], headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})
    label = PROVIDERS[provider]
    try:
        with _opener.open(request, timeout=DISCOVERY_TIMEOUT) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise ValueError("Model list too large")
        entries = json.loads(data)["data"]
        if not isinstance(entries, list):
            raise ValueError("Missing models")
    except HTTPError as error:
        status = error.code
        error.close()
        log.warning("Agent model discovery rejected provider=%s status_code=%s", provider, status)
        if status in (401, 403):
            raise Problem(422, f"{label} rejected the API key or model-list access. Check the key and its permissions.") from None
        if status == 429:
            raise Problem(429, f"{label} is rate limiting model lookups. Try again shortly.") from None
        raise Problem(502, f"{label} could not list models. Try again shortly.") from None
    except (URLError, OSError, HTTPException) as error:
        log.warning("Agent model discovery failed provider=%s error_type=%s", provider, type(error).__name__)
        raise Problem(502, f"Could not reach {label} to list models. Try again.") from None
    except (ValueError, KeyError, TypeError):
        log.warning("Agent model discovery returned invalid data provider=%s", provider)
        raise Problem(502, f"{label} returned an unreadable model list.") from None

    model_ids = set()
    for entry in entries:
        model_id = entry.get("id") if isinstance(entry, dict) else None
        if isinstance(model_id, str):
            if provider == "gemini":
                model_id = model_id.removeprefix("models/")
            if MODEL_ID.fullmatch(model_id):
                model_ids.add(model_id)
    return sorted(model_ids)
