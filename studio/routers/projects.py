import logging
from typing import Annotated

import psycopg
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints

import project_repository

router = APIRouter()
logger = logging.getLogger(__name__)


class ProjectCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]


class Project(BaseModel):
    id: str
    name: str
    created_at: str


@router.get("/api/projects")
def list_projects() -> list[Project]:
    return [Project(**record) for record in project_repository.list_projects()]


@router.post("/api/projects", status_code=201)
def create_project(body: ProjectCreate) -> Project:
    record = project_repository.create_project(body.name)
    return Project(**record)


@router.get("/api/projects/{project_id}")
def get_project(project_id: str) -> dict:
    try:
        return project_repository.project_detail(project_id)
    except psycopg.Error:
        logger.warning("Project details unavailable project_id=%r", project_id)
        raise HTTPException(503, "Could not read the project.") from None
