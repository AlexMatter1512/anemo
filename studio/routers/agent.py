"""Signed-in user's project agent conversation."""

import asyncio
import json
import logging
from collections.abc import Callable
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID

from anemo_domain import store
from fastapi import APIRouter, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from starlette.concurrency import run_in_threadpool

import agent_chat
import agent_configuration
import agent_repository
import agent_species

router = APIRouter()
logger = logging.getLogger(__name__)
running_turns: set[asyncio.Task] = set()
ToolName = Literal["list_videos", "motion_intervals", "inspect_frame", "inspect_frame_range"]
PROJECT_ID_PATTERN = r"^[A-Za-z0-9._-]{1,140}$"
ProjectQuery = Annotated[str | None, Query(pattern=PROJECT_ID_PATTERN)]
EvidenceId = Annotated[str, StringConstraints(pattern=PROJECT_ID_PATTERN)]


class ChatModel(BaseModel):
    provider: Literal["openai", "gemini"]
    model: Annotated[str, StringConstraints(pattern=f"^{agent_configuration.MODEL_ID.pattern}$")]


class ChatCreate(ChatModel):
    project_id: Annotated[str, StringConstraints(pattern=PROJECT_ID_PATTERN)]


class SpeciesCrops(BaseModel):
    model_config = ConfigDict(extra="forbid")

    build_id: EvidenceId
    revision: int = Field(ge=0, strict=True)
    track_id: EvidenceId
    crop_ids: list[EvidenceId] = Field(min_length=1, max_length=3)


class AgentRequest(BaseModel):
    request_id: UUID
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    tools: Annotated[list[ToolName], Field(max_length=4)] | None = None
    reasoning_effort: Literal["", "low", "medium", "high"] = ""
    species_crops: SpeciesCrops | None = None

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
def chats(request: Request, project_id: ProjectQuery = None) -> dict:
    user = request.state.user
    return {"chats": agent_repository.list_chats(
        user.id, project_id=project_id, administrator=user.role == "admin",
    )}


@router.post("/api/agent/chats", status_code=201)
def create_chat(request: Request, body: ChatCreate) -> dict:
    return {"chat": agent_repository.create_chat(request.state.user.id, body.project_id, body.provider, body.model)}


@router.get("/api/agent/chats/{chat_id}")
def history(request: Request, chat_id: str, project_id: ProjectQuery = None) -> dict:
    user = request.state.user
    chat, turns = agent_repository.history(
        user.id, chat_id, administrator=user.role == "admin", project_id=project_id,
    )
    return {"chat": chat, "turns": turns}


@router.patch("/api/agent/chats/{chat_id}")
def set_model(request: Request, chat_id: str, body: ChatModel) -> dict:
    return {"chat": agent_repository.change_model(request.state.user.id, chat_id, body.provider, body.model)}


@router.get("/api/agent/chats/{chat_id}/turns/{request_id}")
def turn_progress(request: Request, chat_id: str, request_id: UUID) -> dict:
    return {"turn": agent_repository.turn_progress(request.state.user.id, chat_id, str(request_id))}


@router.get("/api/agent/chats/{chat_id}/turns/{request_id}/attachments/{index}.jpg")
def attachment(request: Request, chat_id: str, request_id: UUID, index: int) -> Response:
    user = request.state.user
    video, crop = agent_repository.crop_attachment(
        user.id, chat_id, str(request_id), index, administrator=user.role == "admin",
    )
    return Response(agent_species.crop_jpeg(video, crop), media_type="image/jpeg")


def _prepare(user_id: str, chat_id: str, body: AgentRequest):
    return agent_repository.begin(
        user_id, chat_id, str(body.request_id), body.prompt, body.reasoning_effort,
        body.species_crops.model_dump() if body.species_crops is not None else None,
    )


def _images(evidence: dict | None) -> list[dict]:
    return [agent_species.image_part(evidence, crop) for crop in evidence["crops"]] if evidence else []


def _send(user_id: str, chat_id: str, body: AgentRequest, prepared: tuple,
          emit: Callable[[dict], None] | None = None) -> dict:
    turn, chat, reservation = prepared
    if reservation is None:
        return {"turn": turn, "chat": chat}
    (key, system_prompt), recent, round_limit, evidence = reservation
    activity = turn["activity"]
    partial_answer = ""
    last_text_at = 0.0

    def publish():
        if emit is not None:
            emit({"turn": {**turn, "answer": partial_answer, "activity": activity}})

    def report(next_activity: dict):
        nonlocal activity
        activity = next_activity
        agent_repository.save_activity(user_id, chat_id, turn["id"], activity)
        publish()

    def on_text(answer: str):
        nonlocal partial_answer, last_text_at
        partial_answer = answer
        now = monotonic()
        if not answer or now - last_text_at >= 0.05:
            last_text_at = now
            publish()

    status = "complete"
    try:
        for item in recent:
            if old_evidence := item.pop("crop_evidence"):
                item["images"] = _images(old_evidence)
        answer, citations = agent_chat.respond(
            project_id=chat["project_id"], project_name=chat["project_name"],
            provider=turn["provider"], model=turn["model"],
            key=key, system_prompt=system_prompt, recent=recent, prompt=body.prompt, turn_id=turn["id"],
            round_limit=round_limit, enabled_tools=[] if evidence else body.tools, reasoning_effort=body.reasoning_effort,
            attached_images=_images(evidence),
            report=report, on_text=on_text if emit is not None else None,
        )
    except (agent_chat.ProviderProblem, store.Problem, store.ArtifactMissing, store.ArtifactUnavailable) as error:
        status, answer, citations = "failed", str(error), []
    except Exception as error:
        logger.error("Agent request failed user_id=%s chat_id=%s turn_id=%s error_type=%s",
                     user_id, chat_id, turn["id"], type(error).__name__)
        status, answer, citations = "failed", "The agent request failed. Try again.", []
    turn, chat = agent_repository.finish(user_id, chat_id, turn["id"], status, answer, citations)
    return {"turn": turn, "chat": chat}


@router.post("/api/agent/chats/{chat_id}/turns")
def send(request: Request, chat_id: str, body: AgentRequest) -> dict:
    user_id = request.state.user.id
    prepared = _prepare(user_id, chat_id, body)
    return _send(user_id, chat_id, body, prepared)


@router.post("/api/agent/chats/{chat_id}/turns/stream")
async def stream_turn(request: Request, chat_id: str, body: AgentRequest) -> StreamingResponse:
    user_id = request.state.user.id
    prepared = await run_in_threadpool(_prepare, user_id, chat_id, body)
    turn, chat, reservation = prepared
    queue: asyncio.Queue[tuple[str, bool]] = asyncio.Queue(maxsize=1)
    loop = asyncio.get_running_loop()
    closed = False

    def encode(payload: dict) -> str:
        return json.dumps(jsonable_encoder(payload), separators=(",", ":")) + "\n"

    def offer(record: str, done: bool):
        if not closed:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait((record, done))

    def emit(payload: dict):
        loop.call_soon_threadsafe(offer, encode(payload), False)

    async def finish():
        try:
            result = await run_in_threadpool(_send, user_id, chat_id, body, prepared, emit)
        except Exception as error:
            logger.error("Agent stream failed user_id=%s chat_id=%s turn_id=%s error_type=%s",
                         user_id, chat_id, turn["id"], type(error).__name__)
            result = {"error": "The connection to the agent was interrupted. Try again."}
        offer(encode(result), True)

    if reservation is not None:
        task = asyncio.create_task(finish())
        running_turns.add(task)
        task.add_done_callback(running_turns.discard)

    async def records():
        nonlocal closed
        try:
            yield encode({"turn": turn, "chat": chat, "replay": reservation is None})
            if reservation is None:
                return
            while True:
                try:
                    record, done = await asyncio.wait_for(queue.get(), timeout=12)
                except TimeoutError:
                    yield "\n"
                    continue
                yield record
                if done:
                    return
        finally:
            closed = True

    return StreamingResponse(
        records(), media_type="application/x-ndjson",
        headers={"Cache-Control": "private, no-store, no-transform", "X-Accel-Buffering": "no"},
    )
