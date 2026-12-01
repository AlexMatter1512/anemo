"""Administrator view of team activity and video agent access."""

import logging

from anemo_domain.store import database

import agent_configuration as configuration
from agent_repository import used_today

logger = logging.getLogger(__name__)
RECENT_LIMIT = 5


def team_settings() -> dict:
    with database() as db:
        models = configuration.available_models(db)
        members = db.execute(
            """SELECT id, username, role FROM studio_users
               ORDER BY role, username, id"""
        ).fetchall()
        for member in members:
            user_id = member["id"]
            member["daily_limit"] = configuration.daily_limit(db, user_id)
            member["used_today"] = used_today(db, user_id)
            member["enabled_models"] = {
                (row["provider"], row["model"]) for row in configuration.allowed_models(db, user_id)
            }
            member["job_count"] = db.execute(
                "SELECT count(*) AS total FROM jobs WHERE user_id = %s", (user_id,),
            ).fetchone()["total"]
            member["jobs"] = db.execute(
                """SELECT j.id, j.kind, j.status, j.created_at, p.name AS project
                   FROM jobs AS j LEFT JOIN projects AS p ON p.id = j.project_id
                   WHERE j.user_id = %s
                   ORDER BY j.created_at DESC NULLS LAST, j.id DESC LIMIT %s""",
                (user_id, RECENT_LIMIT),
            ).fetchall()
            member["turns"] = db.execute(
                """SELECT t.id, t.provider, t.model, t.status, t.created_at, p.name AS project
                   FROM studio_agent_turns AS t JOIN projects AS p ON p.id = t.project_id
                   WHERE t.user_id = %s
                   ORDER BY t.created_at DESC, t.id DESC LIMIT %s""",
                (user_id, RECENT_LIMIT),
            ).fetchall()
        legacy_jobs = db.execute("SELECT count(*) AS total FROM jobs WHERE user_id IS NULL").fetchone()["total"]
    return {"members": members, "models": models, "legacy_jobs": legacy_jobs}


def save_policy(actor_id: str, user_id: str, daily_limit: int, enabled_models: set[tuple[str, str]]) -> None:
    with database(write=True) as db:
        configuration.save_user_policy(db, user_id, daily_limit, enabled_models)
    logger.info("Agent access updated actor_id=%s user_id=%s enabled_models=%d daily_limit=%d",
                actor_id, user_id, len(enabled_models), daily_limit)
