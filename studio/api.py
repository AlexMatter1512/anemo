import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress
from copy import copy
from ipaddress import IPv6Address, ip_address
from pathlib import Path

from anemo_domain.store import ArtifactMissing, ArtifactUnavailable
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

import agent_configuration
import agent_repository
import auth_repository
import job_repository
from species_provider import initialize_species_provider, provider_worker_loop
from auth_http import AuthGate, retire_service_worker, router as auth_router, signup_router
from dispatch import dispatch_loop
from project_repository import ProjectProblem, initialize_database
from routers.agent import router as agent_router
from routers.annotations import router as annotations_router
from routers.datasets import router as datasets_router
from routers.documents import router as documents_router
from routers.fish import router as fish_router
from routers.fish_media import router as fish_media_router
from routers.fish_review import router as fish_review_router
from routers.fish_sam import router as fish_sam_router
from routers.fish_species import router as fish_species_router
from routers.jobs import router as jobs_router
from routers.models import router as models_router
from routers.projects import router as projects_router
from routers.runs import router as runs_router
from routers.settings import page_router as settings_page_router, router as settings_router
from routers.training import router as training_router
from routers.videos import router as videos_router
from worker_inventory import UNKNOWN_WORKERS, watch_workers


def _filter_login_probe(record: logging.LogRecord) -> bool | logging.LogRecord:
    # Uvicorn supplies the client, method, request target, HTTP version, and status.
    if record.levelno != logging.INFO or not isinstance(record.args, tuple) or len(record.args) != 5:
        return True
    client, method, target, _, _ = record.args
    if method != "GET" or target.partition("?")[0] != "/auth/login":
        return True

    try:
        address = ip_address(client.rpartition(":")[0])
    except ValueError:
        return True
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if not address.is_loopback:
        return True

    # The logger already admitted the original INFO record before running this filter.
    if not logging.getLogger(record.name).isEnabledFor(logging.DEBUG):
        return False
    debug_record = copy(record)
    debug_record.levelno = logging.DEBUG
    debug_record.levelname = logging.getLevelName(logging.DEBUG)
    return debug_record


@asynccontextmanager
async def lifespan(app: FastAPI):
    formatter = logging.Formatter(
        "%(asctime)s.%(msecs)03dZ %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(logging.WARNING)

    await asyncio.to_thread(initialize_database)
    setup_token = await asyncio.to_thread(auth_repository.initialize_auth)
    if setup_token is not None:
        logging.getLogger(__name__).info("Studio first-admin setup token: %s", setup_token)
    await asyncio.to_thread(job_repository.initialize_job_ownership)
    await asyncio.to_thread(agent_configuration.initialize_agent_configuration)
    await asyncio.to_thread(initialize_species_provider)
    await asyncio.to_thread(agent_repository.initialize_agent_history)
    dispatcher = asyncio.create_task(dispatch_loop(), name="job-dispatch")
    provider_worker = asyncio.create_task(provider_worker_loop(), name="species-provider")
    app.state.worker_inventory = UNKNOWN_WORKERS
    worker_inventory = asyncio.create_task(watch_workers(app), name="worker-inventory")
    access_log = logging.getLogger("uvicorn.access")
    access_log.addFilter(_filter_login_probe)
    try:
        yield
    finally:
        access_log.removeFilter(_filter_login_probe)
        dispatcher.cancel()
        provider_worker.cancel()
        worker_inventory.cancel()
        with suppress(asyncio.CancelledError):
            await dispatcher
        with suppress(asyncio.CancelledError):
            await provider_worker
        with suppress(asyncio.CancelledError):
            await worker_inventory


app = FastAPI(title="Anemo Studio", lifespan=lifespan)
app.add_middleware(AuthGate)


@app.exception_handler(ProjectProblem)
async def project_problem(_request: Request, error: ProjectProblem) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=error.status)


@app.exception_handler(ArtifactMissing)
async def artifact_missing(_request: Request, error: ArtifactMissing) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=404)


@app.exception_handler(ArtifactUnavailable)
async def storage_unavailable(_request: Request, error: ArtifactUnavailable) -> JSONResponse:
    logging.getLogger(__name__).warning("Artifact operation failed operation=%s", _request.method)
    return JSONResponse({"detail": str(error)}, status_code=503)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(auth_router)
app.include_router(settings_router)
app.include_router(settings_page_router)
app.include_router(signup_router)
app.add_api_route("/service-worker.js", retire_service_worker, methods=["GET"], include_in_schema=False)
app.include_router(projects_router)
app.include_router(agent_router)
app.include_router(annotations_router)
app.include_router(datasets_router)
app.include_router(documents_router)
app.include_router(fish_router)
app.include_router(fish_media_router)
app.include_router(fish_review_router)
app.include_router(fish_sam_router)
app.include_router(fish_species_router)
app.include_router(jobs_router)
app.include_router(models_router)
app.include_router(runs_router)
app.include_router(training_router)
app.include_router(videos_router)

web_build = Path(__file__).resolve().parents[1] / "web" / "build"
if (web_build / "index.html").is_file():
    app.mount("/", StaticFiles(directory=web_build, html=True), name="web")
