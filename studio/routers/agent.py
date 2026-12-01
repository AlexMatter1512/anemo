"""Signed-in user's project agent conversation."""

import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, StringConstraints, field_validator

import agent_chat
import agent_configuration
import agent_repository

router = APIRouter()
logger = logging.getLogger(__name__)


class AgentRequest(BaseModel):
    request_id: UUID
    provider: Literal["openai", "gemini"]
    model: Annotated[str, StringConstraints(pattern=f"^{agent_configuration.MODEL_ID.pattern}$")]
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

    @field_validator("prompt")
    @classmethod
    def valid_prompt(cls, prompt: str) -> str:
        if "\x00" in prompt:
            raise ValueError("The question contains an invalid character.")
        return prompt


@router.get("/api/agent/models")
def models(request: Request) -> dict:
    return agent_repository.choices(request.state.user.id)


@router.get("/api/projects/{project_id}/agent")
def history(request: Request, project_id: str) -> dict:
    return {"turns": agent_repository.history(request.state.user.id, project_id)}


@router.post("/api/projects/{project_id}/agent")
def send(request: Request, project_id: str, body: AgentRequest) -> dict:
    user_id = request.state.user.id
    turn, reservation = agent_repository.begin(user_id, project_id, str(body.request_id),
                                               body.provider, body.model, body.prompt)
    if reservation is None:
        return {"turn": turn}
    (key, system_prompt), project_name, recent = reservation
    try:
        answer, citations = agent_chat.respond(
            project_id=project_id, project_name=project_name, provider=body.provider, model=body.model,
            key=key, system_prompt=system_prompt, recent=recent, prompt=body.prompt, turn_id=turn["id"],
        )
    except agent_chat.ProviderProblem as error:
        return {"turn": agent_repository.finish(user_id, turn["id"], "failed", str(error), [])}
    except Exception as error:
        logger.error("Agent request failed user_id=%s project_id=%s turn_id=%s error_type=%s",
                     user_id, project_id, turn["id"], type(error).__name__)
        return {"turn": agent_repository.finish(user_id, turn["id"], "failed", "The agent request failed. Try again.", [])}
    return {"turn": agent_repository.finish(user_id, turn["id"], "complete", answer, citations)}
