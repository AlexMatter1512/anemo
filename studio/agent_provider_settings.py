"""Administrator controls for the video agent's providers and system prompt."""

from html import escape
from urllib.parse import parse_qsl

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

import agent_configuration as config
from anemo_domain.store import Problem, database
from auth_pages import _page

router = APIRouter(prefix="/settings/agent", include_in_schema=False)


def _administrator(request: Request) -> str:
    user = request.state.user
    if user.role != "admin":
        raise HTTPException(403, "Only the administrator can manage agent providers.")
    return user.id


def _provider_form(provider: str, settings: dict) -> str:
    label = config.PROVIDERS[provider]
    has_key = settings["has_key"]
    models = escape("\n".join(settings["models"]))
    key_note = '<p class="hint">A key is saved. Leave this blank to keep it.</p>' if has_key else ""
    remove = (
        f'<button type="submit" name="action" value="remove_key">Remove {label} API key</button>'
        if has_key else ""
    )
    return f"""
<section aria-labelledby="{provider}-heading">
    <h2 id="{provider}-heading">{label}</h2>
    <form method="post" action="/settings/agent">
        <input type="hidden" name="provider" value="{provider}">
        <div>
            <label for="{provider}-key">API key</label>
            <input id="{provider}-key" type="password" name="api_key"
                   autocomplete="new-password" spellcheck="false" maxlength="{config.MAX_KEY_LENGTH}">
            {key_note}
        </div>
        <div>
            <label for="{provider}-models">Model IDs</label>
            <textarea id="{provider}-models" name="models" rows="3" spellcheck="false"
                      aria-describedby="{provider}-model-hint" style="width: 100%; font: inherit">{models}</textarea>
            <p id="{provider}-model-hint" class="hint">Enter one exact {label} model ID per line.</p>
        </div>
        <button type="submit" name="action" value="save_provider">Save {label}</button>
        {remove}
    </form>
</section>"""


def _settings_page(*, saved: bool = False, error: str = "", status_code: int = 200) -> HTMLResponse:
    with database() as db:
        prompt = escape(config.system_prompt(db))
        providers = config.provider_settings(db)

    notice = '<p role="status">Settings saved.</p>' if saved else ""
    key_help = ""
    if not config.encryption_ready():
        key_help = (
            f'<p class="hint">Set <code>{config.ENCRYPTION_KEY_ENV}</code> to a valid Fernet key on Studio '
            'to save provider API keys.</p>'
        )
    forms = "".join(_provider_form(provider, providers[provider]) for provider in config.PROVIDERS)
    return _page(
        "Agent providers",
        "Configure the team’s shared provider keys, model catalog, and system prompt.",
        f"""{notice}{key_help}
<form method="post" action="/settings/agent">
    <input type="hidden" name="action" value="save_prompt">
    <div>
        <label for="system-prompt">System prompt</label>
        <textarea id="system-prompt" name="system_prompt" rows="5"
                  maxlength="{config.MAX_PROMPT_LENGTH}" style="width: 100%; font: inherit">{prompt}</textarea>
    </div>
    <button type="submit">Save system prompt</button>
</form>
{forms}
<p><a href="/settings/team">Manage team model access</a></p>
<p><a href="/settings">Back to settings</a></p>""",
        error=error,
        status_code=status_code,
    )


async def _form(request: Request) -> dict[str, str]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Submit the agent settings form.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 128 * 1024:
            raise HTTPException(413, "The agent settings form is too large.")
        body.extend(chunk)
    try:
        fields = parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=4, errors="strict")
    except ValueError:
        raise HTTPException(400, "The agent settings form is invalid.") from None
    return dict(fields)


@router.get("")
def agent_settings(request: Request) -> HTMLResponse:
    _administrator(request)
    return _settings_page(saved=request.query_params.get("saved") == "1")


@router.post("")
async def save_agent_settings(request: Request) -> Response:
    actor_id = _administrator(request)
    values = await _form(request)
    try:
        match values.get("action"):
            case "save_prompt":
                await run_in_threadpool(config.save_system_prompt, actor_id, values.get("system_prompt", ""))
            case "save_provider":
                await run_in_threadpool(
                    config.save_provider, actor_id, values.get("provider", ""),
                    values.get("models", ""), values.get("api_key", ""),
                )
            case "remove_key":
                await run_in_threadpool(config.remove_provider_key, actor_id, values.get("provider", ""))
            case _:
                raise Problem(422, "Choose an agent settings action.")
    except Problem as error:
        return await run_in_threadpool(_settings_page, error=str(error), status_code=error.status)
    return RedirectResponse("/settings/agent?saved=1", status_code=303)
