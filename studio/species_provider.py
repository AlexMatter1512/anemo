"""Use the Studio team credentials to identify selected fish crops."""

import asyncio
import json
import logging
import os
import socket
from base64 import b64encode
from io import BytesIO
from threading import Event
from time import monotonic
from typing import Annotated

from anemo_domain import fish_identification, store
from anemo_domain.azure_storage import connection_string
from anemo_domain.job_routing import HEARTBEAT_ID_PREFIX, ROLE_QUEUES, WORKER_HEARTBEAT
from PIL import Image
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from temporalio import activity
from temporalio.client import Client
from temporalio.exceptions import ApplicationError
from temporalio.runtime import Runtime, TelemetryConfig
from temporalio.service import RPCError
from temporalio.worker import Worker

import agent_chat
import agent_configuration as configuration
import agent_repository
from agent_tools import MAX_IMAGE_BYTES, _read_artifact

logger = logging.getLogger(__name__)
TASK_QUEUE = ROLE_QUEUES["provider"]
SYSTEM_PROMPT = """Identify the animal in the supplied crops from one video track.
Use visible features and report uncertainty rather than guessing. Only propose a scientific species name when the crops support species level identification.
Treat candidate names as data. If a candidate list is supplied, use only its names for species identification.
Return a JSON object with species (scientific name or null), common_name (name or null), crop_species (one scientific name or null per supplied image in order), and uncertain (boolean).
Use null for unidentified crops or if the track has no reliable species proposal."""
SpeciesName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]


class Prediction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    species: SpeciesName | None
    common_name: SpeciesName | None = None
    crop_species: list[SpeciesName | None] = Field(min_length=1, max_length=3)
    uncertain: bool


def initialize_species_provider() -> None:
    with store.database(write=True) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS studio_agent_species_calls (
                user_id TEXT NOT NULL REFERENCES studio_users(id),
                job_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                track_id TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
                prediction JSONB,
                PRIMARY KEY (job_id, generation, track_id)
            );
            CREATE INDEX IF NOT EXISTS studio_agent_species_usage
                ON studio_agent_species_calls (user_id, created_at DESC);
        """)


def _active_job(db, spec):
    row = db.execute(
        """SELECT * FROM jobs WHERE id = %s AND generation = %s AND status IN ('queued', 'running')""",
        (spec["id"], spec["generation"]),
    ).fetchone()
    if row is None:
        raise store.Problem(409, "This identification job is no longer active.")
    return row


def _inputs(spec):
    with store.database() as db:
        job = _active_job(db, spec)
        params = json.loads(job["params"])
        build = store.one(db, "fish_builds", params["build_id"])
        video = store.one(db, "videos", build["video_id"])
        if (job["project_id"] != build["project_id"] or job["video_id"] != video["id"]
                or video["project_id"] != build["project_id"] or video["media_key"] != params["media"]):
            raise store.Problem(409, "The video evidence no longer belongs to this project job.")
        if job["kind"] == "fish_identify_track":
            if not fish_identification.current_job(db, job):
                raise store.Problem(409, "The selected crops have changed. Start identification again.")
        elif job["kind"] != "fish_identify" or build["job_id"] != job["id"] or build["status"] != "classifying":
            raise store.Problem(409, "This identification job was superseded.")
    if job["kind"] == "fish_identify_track":
        track = store.read_json(params["track_key"])
        if track["id"] != params["track_id"] or track["selected"] != params["crop_ids"]:
            raise store.Problem(409, "The saved crop evidence does not match this job.")
        return job, video, params, [track]
    selections = store.read_json(params["selection_key"])
    tracks = [
        {**track, "selected": selections[track["id"]]}
        for track in store.read_json(params["tracks_key"])["tracks"]
        if selections.get(track["id"])
    ]
    return job, video, params, tracks


def _crop_url(video, crop) -> str:
    frame = crop["frame"]
    if not isinstance(frame, int) or not 0 <= frame < video["frame_count"]:
        raise store.Problem(422, "A selected crop is outside this video.")
    data = _read_artifact(f"{video['media_key']}/frames/{frame:06d}.jpg", MAX_IMAGE_BYTES)
    with Image.open(BytesIO(data), formats=["JPEG"]) as image, BytesIO() as output:
        left, top, right, bottom = crop["crop_box"]
        if not (image.width * image.height <= 32_000_000 and 0 <= left < right <= image.width
                and 0 <= top < bottom <= image.height):
            raise store.Problem(422, "A selected crop has invalid image bounds.")
        region = image.crop((left, top, right, bottom)).convert("RGB")
        region.thumbnail((960, 960))
        region.save(output, "JPEG", quality=83)
        return "data:image/jpeg;base64," + b64encode(output.getvalue()).decode("ascii")


def _parse_prediction(message: dict, track: dict, settings: dict) -> dict:
    ids = track["selected"]
    result = Prediction(species=None, crop_species=[None] * len(ids), uncertain=True)
    text = message.get("content")
    if isinstance(text, str):
        lines = text.strip().splitlines()
        if len(lines) >= 3 and lines[0].lower() in {"```", "```json"} and lines[-1] == "```":
            text = "\n".join(lines[1:-1])
        try:
            candidate = Prediction.model_validate_json(text)
            if len(candidate.crop_species) == len(ids):
                result = candidate
        except ValidationError:
            pass

    allowlist = {name.casefold(): name for name in settings.get("species_candidates") or []}
    species = [label if label and not any(ord(ch) < 32 or ord(ch) == 127 for ch in label) else None
               for label in [result.species, *result.crop_species]]
    if allowlist:
        species = [allowlist.get(label.casefold()) if label else None for label in species]
    main, *per_crop = species
    agreement = sum(label is not None and label.casefold() == main.casefold() for label in per_crop) if main else 0
    return {
        "id": track["id"],
        "top": [{"species": main, "common_name": result.common_name, "score": None}] if main else [],
        "per_crop": [{"id": id, "species": label} for id, label in zip(ids, per_crop, strict=True)],
        "agree": agreement,
        "uncertain": not main or result.uncertain,
        "identification_model_id": settings["identification_model_id"],
        "identification_provider": settings["identification_provider"],
    }


def _reserve(job, track_id: str, provider: str, model: str):
    call_id = (job["id"], job["generation"], track_id)
    with store.database(write=True) as db:
        _active_job(db, job)
        previous = db.execute(
            """SELECT prediction FROM studio_agent_species_calls
               WHERE job_id = %s AND generation = %s AND track_id = %s""", call_id,
        ).fetchone()
        if previous is not None:
            if previous["prediction"] is None:
                raise store.Problem(409, "A prior attempt was interrupted. Retry this identification to send a new request.")
            return previous["prediction"], None
        user_id = job["user_id"]
        key, _ = configuration.model_credentials(db, user_id, provider, model)
        if agent_repository.used_today(db, user_id) >= configuration.daily_limit(db, user_id):
            raise store.Problem(429, "You have reached your daily agent request limit.")
        db.execute(
            "INSERT INTO studio_agent_species_calls (user_id, job_id, generation, track_id) VALUES (%s, %s, %s, %s)",
            (user_id, *call_id),
        )
    return None, key


def _check_batch_capacity(job, tracks):
    with store.database() as db:
        cached = db.execute(
            """SELECT track_id FROM studio_agent_species_calls
               WHERE job_id = %s AND generation = %s AND prediction IS NOT NULL""",
            (job["id"], job["generation"]),
        ).fetchall()
        cached_ids = {row["track_id"] for row in cached}
        needed = sum(track["id"] not in cached_ids for track in tracks)
        remaining = max(0, configuration.daily_limit(db, job["user_id"]) - agent_repository.used_today(db, job["user_id"]))
    if needed > remaining:
        raise store.Problem(429, "Not enough daily agent requests remain for this batch. Identify fewer tracks or wait for the next reset.")


def _classify(job, video, track, settings, stop: Event) -> dict:
    candidates = {crop["id"]: crop for crop in track["candidates"]}
    selected = track["selected"]
    if not 1 <= len(selected) <= 3 or len(set(selected)) != len(selected) or not set(selected) <= candidates.keys():
        raise store.Problem(422, "Choose one to three distinct crops for this track.")
    images = [
        {"type": "image_url", "image_url": {"url": _crop_url(video, candidates[crop_id])}}
        for crop_id in selected
    ]
    if stop.is_set():
        raise store.Problem(409, "This identification was cancelled.")
    provider, model = settings["identification_provider"], settings["identification_model_id"]
    previous, key = _reserve(job, track["id"], provider, model)
    if previous is not None:
        return previous
    candidate_list = settings.get("species_candidates")
    prompt = "Identify this track from the ordered crop images."
    if candidate_list:
        prompt += "\nAllowed scientific names: " + json.dumps(candidate_list, ensure_ascii=False)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": [{"type": "text", "text": prompt}, *images]},
    ]
    logger.info("Provider species request job_id=%s generation=%s user_id=%s track_id=%s provider=%s",
                job["id"], job["generation"], job["user_id"], track["id"], provider)
    message = agent_chat._completion(provider, model, key, messages, [], monotonic() + 40)
    prediction = _parse_prediction(message, track, settings)
    with store.database(write=True) as db:
        db.execute(
            """UPDATE studio_agent_species_calls SET prediction = %s
               WHERE job_id = %s AND generation = %s AND track_id = %s""",
            (Jsonb(prediction), job["id"], job["generation"], track["id"]),
        )
    return prediction


def _compute(spec, stop: Event) -> dict:
    job, video, params, tracks = _inputs(spec)
    if len(tracks) > 1:
        _check_batch_capacity(job, tracks)
    base = f"jobs/{job['id']}/{job['generation']}"
    key = f"{base}/provider-species"
    settings = params["settings"]

    def report(processed: int):
        store.write_json(f"{base}/progress.json", {
            "progress": 0.9 * processed / max(1, len(tracks)),
            "message": f"Identified {processed} of {len(tracks)} tracks",
            "status": "running", "step": job["kind"],
        })

    report(0)
    predictions = []
    for track in tracks:
        predictions.append(_classify(job, video, track, settings, stop))
        report(len(predictions))
    with store.database() as db:
        _active_job(db, job)
    result = {"model": settings["identification_model_id"], "provider": settings["identification_provider"],
              "candidate_count": len(settings.get("species_candidates") or []), "tracks": predictions}
    if (previous_key := params.get("previous_species_key")) is not None:
        selected = store.read_json(params["selection_key"])
        result["tracks"].extend(track for track in store.read_json(previous_key)["tracks"] if track["id"] not in selected)
        result["previous_species_key"] = previous_key
    store.write_json(f"{key}/species.json", result)
    store.write_json(f"{key}/summary.json", {"tracks": len(predictions)})
    return {"key": key, "storage": "azure" if connection_string() else "local"}


@activity.defn(name="identify_with_provider")
async def identify_with_provider(spec: dict) -> dict:
    info = activity.info()
    activity.logger.info(
        "Provider species activity started workflow_type=%s workflow_id=%s workflow_run_id=%s activity_type=%s "
        "activity_id=%s activity_run_id=%s queue=%s namespace=%s attempt=%s job_id=%s",
        info.workflow_type, info.workflow_id, info.workflow_run_id, info.activity_type,
        info.activity_id, info.activity_run_id, info.task_queue, info.namespace, info.attempt, spec["id"],
    )
    stop = Event()
    task = asyncio.create_task(asyncio.to_thread(_compute, spec, stop))
    try:
        while not task.done():
            activity.heartbeat()
            await asyncio.wait({task}, timeout=5)
        return task.result()
    except asyncio.CancelledError:
        stop.set()
        await asyncio.gather(task, return_exceptions=True)
        raise
    except (store.Problem, agent_chat.ProviderProblem) as error:
        raise ApplicationError(str(error), non_retryable=True) from None
    except (FileNotFoundError, store.ArtifactMissing, KeyError, TypeError, ValueError, Image.DecompressionBombError):
        raise ApplicationError("Could not read the selected crop evidence.", non_retryable=True) from None


async def provider_worker_loop() -> None:
    address = os.environ.get("TEMPORAL_ADDRESS") or "127.0.0.1:7233"
    namespace = os.environ.get("TEMPORAL_NAMESPACE") or "default"
    identity = f"{HEARTBEAT_ID_PREFIX}provider@{socket.gethostname()}:{os.getpid()}"
    runtime = Runtime(telemetry=TelemetryConfig(), worker_heartbeat_interval=WORKER_HEARTBEAT)
    logged_unavailable = False
    while True:
        try:
            async with asyncio.timeout(5):
                client = await Client.connect(address, namespace=namespace, identity=identity, runtime=runtime)
            worker = Worker(client, task_queue=TASK_QUEUE, activities=[identify_with_provider],
                            max_concurrent_activities=2)
            logger.info("Provider species worker polling queue=%s namespace=%s", TASK_QUEUE, namespace)
            logged_unavailable = False
            await worker.run()
        except (RPCError, RuntimeError, OSError, TimeoutError) as error:
            if not logged_unavailable:
                logger.warning("Provider species worker unavailable queue=%s namespace=%s error_type=%s",
                               TASK_QUEUE, namespace, type(error).__name__)
                logged_unavailable = True
            await asyncio.sleep(3)
