from contextlib import asynccontextmanager

from fastapi import FastAPI

from project_repository import initialize_database
from routers.projects import router as projects_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    initialize_database()
    yield


app = FastAPI(title="Anemo Studio", lifespan=lifespan)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(projects_router)
