from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints

import project_repository

router = APIRouter()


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
