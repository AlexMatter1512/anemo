"""Persist project chats and reserve quota before calling a model."""

import logging

from anemo_domain.store import Problem, database
from psycopg.types.json import Jsonb

import agent_configuration as configuration

logger = logging.getLogger(__name__)
ABANDONED = "The request was interrupted. You can try again."
TURN_COLUMNS = "id, provider, model, prompt, answer, citations, status, created_at"


def initialize_agent_history() -> None:
    with database(write=True) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS studio_agent_turns (
                user_id TEXT NOT NULL REFERENCES studio_users(id),
                id TEXT NOT NULL,
                project_id TEXT NOT NULL REFERENCES projects(id),
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                prompt TEXT NOT NULL,
                answer TEXT NOT NULL DEFAULT '',
                citations JSONB NOT NULL DEFAULT '[]',
                status TEXT NOT NULL CHECK (status IN ('running', 'complete', 'failed')),
                created_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
                PRIMARY KEY (user_id, id)
            );
            CREATE INDEX IF NOT EXISTS studio_agent_turns_history
                ON studio_agent_turns (user_id, project_id, created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS studio_agent_turns_usage
                ON studio_agent_turns (user_id, created_at DESC);
        """)


def used_today(db, user_id: str) -> int:
    return db.execute(
        """SELECT count(*) AS used FROM studio_agent_turns
           WHERE user_id = %s AND created_at >= date_trunc('day', statement_timestamp(), 'UTC')""",
        (user_id,),
    ).fetchone()["used"]


def choices(user_id: str) -> dict:
    with database() as db:
        return {
            "models": configuration.allowed_models(db, user_id),
            "daily_limit": configuration.daily_limit(db, user_id),
            "used_today": used_today(db, user_id),
        }


def _require_project(db, project_id: str) -> str:
    project = db.execute("SELECT name FROM projects WHERE id = %s", (project_id,)).fetchone()
    if not project:
        raise Problem(404, "Project does not exist.")
    return project["name"]


def history(user_id: str, project_id: str) -> list[dict]:
    with database() as db:
        _require_project(db, project_id)
        rows = db.execute(
            f"""SELECT {TURN_COLUMNS}, (
                    status = 'running' AND created_at <= statement_timestamp() - INTERVAL '5 minutes'
                ) AS interrupted
                FROM studio_agent_turns WHERE user_id = %s AND project_id = %s
                ORDER BY created_at DESC, id DESC LIMIT 100""",
            (user_id, project_id),
        ).fetchall()
    for row in rows:
        if row.pop("interrupted"):
            row.update(status="failed", answer=ABANDONED)
    return list(reversed(rows))


def begin(user_id: str, project_id: str, turn_id: str, provider: str, model: str, prompt: str):
    with database(write=True) as db:
        project_name = _require_project(db, project_id)
        db.execute(
            """UPDATE studio_agent_turns SET status = 'failed', answer = %s
               WHERE user_id = %s AND status = 'running'
                 AND created_at <= statement_timestamp() - INTERVAL '5 minutes'""",
            (ABANDONED, user_id),
        )
        previous = db.execute(
            f"SELECT project_id, {TURN_COLUMNS} FROM studio_agent_turns WHERE user_id = %s AND id = %s",
            (user_id, turn_id),
        ).fetchone()
        if previous:
            if (previous.pop("project_id"), previous["provider"], previous["model"], previous["prompt"]) != (
                project_id, provider, model, prompt,
            ):
                raise Problem(409, "That request ID has already been used.")
            return previous, None
        if db.execute(
            "SELECT 1 FROM studio_agent_turns WHERE user_id = %s AND status = 'running' LIMIT 1", (user_id,),
        ).fetchone():
            raise Problem(409, "An agent request is already in progress.")
        if used_today(db, user_id) >= configuration.daily_limit(db, user_id):
            raise Problem(429, "You have reached your daily agent request limit.")
        credentials = configuration.model_credentials(db, user_id, provider, model)
        recent = db.execute(
            """SELECT prompt, answer FROM studio_agent_turns
               WHERE user_id = %s AND project_id = %s AND status = 'complete'
               ORDER BY created_at DESC, id DESC LIMIT 8""",
            (user_id, project_id),
        ).fetchall()
        row = db.execute(
            f"""INSERT INTO studio_agent_turns (user_id, id, project_id, provider, model, prompt, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'running') RETURNING {TURN_COLUMNS}""",
            (user_id, turn_id, project_id, provider, model, prompt),
        ).fetchone()
    logger.info("Agent request reserved user_id=%s project_id=%s turn_id=%s provider=%s",
                user_id, project_id, turn_id, provider)
    return row, (credentials, project_name, list(reversed(recent)))


def finish(user_id: str, turn_id: str, status: str, answer: str, citations: list[dict]) -> dict:
    with database(write=True) as db:
        row = db.execute(
            f"""UPDATE studio_agent_turns SET status = %s, answer = %s, citations = %s
                WHERE user_id = %s AND id = %s AND status = 'running' RETURNING {TURN_COLUMNS}""",
            (status, answer, Jsonb(citations), user_id, turn_id),
        ).fetchone()
        if row is None:
            row = db.execute(
                f"SELECT {TURN_COLUMNS} FROM studio_agent_turns WHERE user_id = %s AND id = %s", (user_id, turn_id),
            ).fetchone()
    logger.info("Agent request finished user_id=%s turn_id=%s status=%s", user_id, turn_id, row["status"])
    return row
