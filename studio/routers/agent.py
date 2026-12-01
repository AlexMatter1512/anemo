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


class ChatModel(BaseModel):
    provider: Literal["openai", "gemini"]
    model: Annotated[str, StringConstraints(pattern=f"^{agent_configuration.MODEL_ID.pattern}$")]


class ChatCreate(ChatModel):
    project_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,140}$")]


class AgentRequest(BaseModel):
    request_id: UUID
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


@router.get("/api/agent/chats")
def chats(request: Request) -> dict:
    return {"chats": agent_repository.list_chats(request.state.user.id)}


@router.post("/api/agent/chats", status_code=201)
def create_chat(request: Request, body: ChatCreate) -> dict:
    return {"chat": agent_repository.create_chat(request.state.user.id, body.project_id, body.provider, body.model)}


@router.get("/api/agent/chats/{chat_id}")
def history(request: Request, chat_id: str) -> dict:
    chat, turns = agent_repository.history(request.state.user.id, chat_id)
    return {"chat": chat, "turns": turns}


@router.patch("/api/agent/chats/{chat_id}")
def set_model(request: Request, chat_id: str, body: ChatModel) -> dict:
    return {"chat": agent_repository.change_model(request.state.user.id, chat_id, body.provider, body.model)}


@router.get("/api/agent/chats/{chat_id}/turns/{request_id}")
def turn_progress(request: Request, chat_id: str, request_id: UUID) -> dict:
    return {"turn": agent_repository.turn_progress(request.state.user.id, chat_id, str(request_id))}


@router.post("/api/agent/chats/{chat_id}/turns")
def send(request: Request, chat_id: str, body: AgentRequest) -> dict:
    user_id = request.state.user.id
    turn, chat, reservation = agent_repository.begin(user_id, chat_id, str(body.request_id), body.prompt)
    if reservation is None:
        return {"turn": turn, "chat": chat}
    (key, system_prompt), recent, round_limit = reservation
    status = "complete"
    try:
        answer, citations = agent_chat.respond(
            project_id=chat["project_id"], project_name=chat["project_name"],
            provider=turn["provider"], model=turn["model"],
            key=key, system_prompt=system_prompt, recent=recent, prompt=body.prompt, turn_id=turn["id"],
            round_limit=round_limit,
            report=lambda activity: agent_repository.save_activity(user_id, chat_id, turn["id"], activity),
        )
    except agent_chat.ProviderProblem as error:
        status, answer, citations = "failed", str(error), []
    except Exception as error:
        logger.error("Agent request failed user_id=%s chat_id=%s turn_id=%s error_type=%s",
                     user_id, chat_id, turn["id"], type(error).__name__)
        status, answer, citations = "failed", "The agent request failed. Try again.", []
    turn, chat = agent_repository.finish(user_id, chat_id, turn["id"], status, answer, citations)
    return {"turn": turn, "chat": chat}
