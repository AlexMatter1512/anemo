"""Signed-in settings data and administrator controls."""

from typing import Annotated, Literal

from anemo_domain.store import Problem, database
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

import agent_configuration as config
import agent_provider_models
import auth_repository as accounts
import team_repository
from auth_http import SIGNUP_PATH, _origin

router = APIRouter(prefix="/api/settings")
page_router = APIRouter(include_in_schema=False)
Provider = Literal["openai", "gemini"]
ModelId = Annotated[str, Field(pattern=f"^{config.MODEL_ID.pattern}$")]
RoundLimit = Annotated[int, Field(strict=True, ge=1, le=config.MAX_ROUND_LIMIT)]


class ModelOption(BaseModel):
    provider: Provider
    model: ModelId


class TeamPolicy(BaseModel):
    daily_limit: Annotated[int, Field(strict=True, ge=0, le=config.MAX_DAILY_LIMIT)]
    enabled_models: Annotated[list[ModelOption], Field(max_length=config.MAX_MODELS * len(config.PROVIDERS))]


class AgentSettings(BaseModel):
    action: Literal["save_prompt", "save_key", "save_models", "remove_key"]
    provider: Provider | None = None
    system_prompt: Annotated[str, Field(max_length=config.MAX_PROMPT_LENGTH)] = ""
    models: Annotated[list[ModelId], Field(max_length=config.MAX_MODELS)] | None = None
    round_limits: Annotated[dict[ModelId, RoundLimit], Field(max_length=config.MAX_MODELS)] | None = None
    api_key: Annotated[str, Field(max_length=config.MAX_KEY_LENGTH)] = ""


def _administrator(request: Request) -> accounts.User:
    user = request.state.user
    if user.role != "admin":
        raise HTTPException(403, "Only the administrator can manage these settings.")
    return user


@page_router.get("/settings")
@page_router.get("/settings/team")
@page_router.get("/settings/agent")
def settings_page_redirect(request: Request) -> RedirectResponse:
    # Use a relative target so the public HTTPS scheme survives the tunnel.
    query = "?" + request.url.query if request.url.query else ""
    return RedirectResponse(request.url.path + "/" + query, 308)


@router.get("")
def session(request: Request) -> dict:
    user = request.state.user
    return {"username": user.username, "role": user.role}


@router.get("/agent")
def agent_settings(request: Request) -> dict:
    _administrator(request)
    with database() as db:
        prompt = config.system_prompt(db)
        settings = config.provider_settings(db)
    return {
        "system_prompt": prompt,
        "encryption_ready": config.encryption_ready(),
        "max_models": config.MAX_MODELS,
        "default_round_limit": config.DEFAULT_ROUND_LIMIT,
        "max_round_limit": config.MAX_ROUND_LIMIT,
        "providers": [{"id": provider, "label": label, **settings[provider]}
                      for provider, label in config.PROVIDERS.items()],
    }


@router.get("/agent/{provider}/models")
def agent_models(request: Request, provider: Provider) -> dict:
    _administrator(request)
    with database() as db:
        key = config.provider_key(db, provider)
    return {"models": agent_provider_models.discover_models(provider, key)}


def _save_provider_key(actor_id: str, provider: Provider, api_key: str) -> list[str]:
    key, encrypted_key = config.prepare_provider_key(api_key)
    models = agent_provider_models.discover_models(provider, key)
    config.save_provider_key(actor_id, provider, encrypted_key)
    return models


def _save_provider_models(
    actor_id: str, provider: Provider, models: set[str], round_limits: dict[str, int] | None,
) -> None:
    with database() as db:
        previous = config.saved_provider_models(db, provider)
        additions = models - previous
        key = config.provider_key(db, provider) if additions else None
    if key is not None and not additions <= set(agent_provider_models.discover_models(provider, key)):
        raise Problem(422, "Some selected models are unavailable. Refresh the model list and try again.")
    config.save_provider_models(
        actor_id, provider, models, previous=previous, verified_key=key, round_limits=round_limits,
    )


@router.post("/agent")
async def save_agent_settings(request: Request) -> dict:
    actor = _administrator(request)
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/json":
        raise HTTPException(415, "Submit the provider settings as JSON.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 128 * 1024:
            raise HTTPException(413, "The agent settings are too large.")
        body.extend(chunk)
    try:
        settings = AgentSettings.model_validate_json(body)
    except ValidationError:
        # A validation response must not echo any submitted provider key.
        raise HTTPException(422, "Check the settings fields and try again.") from None
    if settings.action == "save_prompt":
        await run_in_threadpool(config.save_system_prompt, actor.id, settings.system_prompt)
    elif settings.provider is None:
        raise HTTPException(422, "Choose OpenAI or Gemini.")
    elif settings.action == "save_key":
        models = await run_in_threadpool(_save_provider_key, actor.id, settings.provider, settings.api_key)
        return {"saved": True, "models": models}
    elif settings.action == "save_models":
        if settings.models is None:
            raise HTTPException(422, "Submit the selected model IDs.")
        await run_in_threadpool(
            _save_provider_models, actor.id, settings.provider, set(settings.models), settings.round_limits,
        )
    else:
        await run_in_threadpool(config.remove_provider_key, actor.id, settings.provider)
    return {"saved": True}


@router.get("/team")
def team_settings(request: Request) -> dict:
    _administrator(request)
    settings = team_repository.team_settings()
    for member in settings["members"]:
        member["enabled_models"] = sorted(member["enabled_models"])
    return settings


@page_router.post("/auth/invitations")
@router.post("/team/invitations")
def issue_invitation(request: Request) -> dict:
    actor = _administrator(request)
    try:
        token = accounts.issue_invitation(actor.id)
    except accounts.AuthProblem as error:
        raise HTTPException(error.status, str(error)) from None
    return {"invite_url": f"{_origin(request)}{SIGNUP_PATH}#{token}", "invite_token": token}


@router.post("/team/{user_id}")
def save_team_policy(request: Request, user_id: str, policy: TeamPolicy) -> dict:
    actor = _administrator(request)
    enabled_models = {(model.provider, model.model) for model in policy.enabled_models}
    team_repository.save_policy(actor.id, user_id, policy.daily_limit, enabled_models)
    return {"saved": True}
