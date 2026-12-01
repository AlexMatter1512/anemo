"""Persist project chats and reserve quota before calling a model."""

import logging

import psycopg
from anemo_domain.store import Problem, database, uid
from psycopg.types.json import Jsonb

import agent_configuration as configuration
import agent_species

logger = logging.getLogger(__name__)
ABANDONED = "The request was interrupted. You can try again."
TURN_COLUMNS = "id, provider, model, prompt, answer, citations, activity, status, created_at, crop_evidence"
IS_INTERRUPTED = "status = 'running' AND created_at <= statement_timestamp() - INTERVAL '5 minutes'"
CHAT_COLUMNS = """c.id, c.project_id, p.name AS project_name, c.title, c.provider,
                  c.model, c.created_at, c.updated_at, u.username AS owner_name,
                  (c.user_id = %s) AS can_continue"""
CHAT_SOURCE = """studio_agent_chats AS c JOIN projects AS p ON p.id = c.project_id
                 JOIN studio_users AS u ON u.id = c.user_id"""


def initialize_agent_history() -> None:
    with database(write=True) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS studio_agent_chats (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES studio_users(id),
                project_id TEXT NOT NULL REFERENCES projects(id),
                title TEXT NOT NULL DEFAULT 'New chat',
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT statement_timestamp()
            );
            CREATE INDEX IF NOT EXISTS studio_agent_chats_by_user
                ON studio_agent_chats (user_id, updated_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS studio_agent_chats_by_project
                ON studio_agent_chats (project_id, updated_at DESC, id DESC);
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
            ALTER TABLE studio_agent_turns ADD COLUMN IF NOT EXISTS chat_id TEXT REFERENCES studio_agent_chats(id);
            ALTER TABLE studio_agent_turns ADD COLUMN IF NOT EXISTS activity JSONB NOT NULL
                DEFAULT '{"thinking":[],"tools":[]}';
            ALTER TABLE studio_agent_turns ADD COLUMN IF NOT EXISTS crop_evidence JSONB;

            WITH legacy AS (
                SELECT DISTINCT ON (t.user_id, t.project_id)
                    t.user_id, t.project_id, t.provider, t.model, t.created_at AS updated_at,
                    min(t.created_at) OVER (PARTITION BY t.user_id, t.project_id) AS created_at,
                    first_value(t.prompt) OVER (PARTITION BY t.user_id, t.project_id
                                               ORDER BY t.created_at, t.id) AS prompt
                FROM studio_agent_turns AS t WHERE t.chat_id IS NULL
                ORDER BY t.user_id, t.project_id, t.created_at DESC, t.id DESC
            ), migrated AS (
                INSERT INTO studio_agent_chats (id, user_id, project_id, title, provider, model, created_at, updated_at)
                SELECT gen_random_uuid()::text, user_id, project_id,
                       left(trim(regexp_replace(prompt, '[[:space:]]+', ' ', 'g')), 72),
                       provider, model, created_at, updated_at
                FROM legacy RETURNING id, user_id, project_id
            )
            UPDATE studio_agent_turns AS t SET chat_id = c.id
            FROM migrated AS c WHERE t.chat_id IS NULL AND t.user_id = c.user_id AND t.project_id = c.project_id;

            ALTER TABLE studio_agent_turns ALTER COLUMN chat_id SET NOT NULL;
            DROP INDEX IF EXISTS studio_agent_turns_history;
            CREATE INDEX IF NOT EXISTS studio_agent_turns_chat_history
                ON studio_agent_turns (chat_id, created_at DESC, id DESC);
            CREATE INDEX IF NOT EXISTS studio_agent_turns_usage
                ON studio_agent_turns (user_id, created_at DESC);
        """)


def used_today(db, user_id: str) -> int:
    return db.execute(
        """SELECT
            (SELECT count(*) FROM studio_agent_turns
             WHERE user_id = %s AND created_at >= date_trunc('day', statement_timestamp(), 'UTC'))
          + (SELECT count(*) FROM studio_agent_species_calls
             WHERE user_id = %s AND created_at >= date_trunc('day', statement_timestamp(), 'UTC')) AS used""",
        (user_id, user_id),
    ).fetchone()["used"]


def choices(user_id: str) -> dict:
    with database() as db:
        models = configuration.allowed_models(db, user_id)
        for model in models:
            efforts = configuration.reasoning_efforts(model["provider"], model["model"])
            if efforts:
                model["reasoning_efforts"] = efforts
        return {
            "models": models,
            "daily_limit": configuration.daily_limit(db, user_id),
            "used_today": used_today(db, user_id),
        }


def _require_project(db, project_id: str) -> None:
    if not db.execute("SELECT 1 FROM projects WHERE id = %s", (project_id,)).fetchone():
        raise Problem(404, "Project does not exist.")


def _chat(db, user_id: str, chat_id: str, *, administrator: bool = False,
          project_id: str | None = None) -> dict:
    chat = db.execute(
        f"""SELECT {CHAT_COLUMNS} FROM {CHAT_SOURCE}
            WHERE c.id = %s AND (c.user_id = %s OR %s)
              AND (%s::text IS NULL OR c.project_id = %s)""",
        (user_id, chat_id, user_id, administrator, project_id, project_id),
    ).fetchone()
    if chat is None:
        raise Problem(404, "Chat does not exist.")
    return chat


def _require_model(db, user_id: str, provider: str, model: str) -> None:
    if {"provider": provider, "model": model} not in configuration.allowed_models(db, user_id):
        raise Problem(403, "That model is not enabled for your account.")


def list_chats(user_id: str, *, project_id: str | None = None, administrator: bool = False) -> list[dict]:
    with database() as db:
        return db.execute(
            f"""SELECT {CHAT_COLUMNS} FROM {CHAT_SOURCE}
                WHERE (c.user_id = %s OR %s) AND (%s::text IS NULL OR c.project_id = %s)
                ORDER BY c.updated_at DESC, c.id DESC""",
            (user_id, user_id, administrator, project_id, project_id),
        ).fetchall()


def create_chat(user_id: str, project_id: str, provider: str, model: str) -> dict:
    chat_id = uid()
    with database(write=True) as db:
        _require_project(db, project_id)
        _require_model(db, user_id, provider, model)
        db.execute(
            """INSERT INTO studio_agent_chats (id, user_id, project_id, provider, model)
               VALUES (%s, %s, %s, %s, %s)""", (chat_id, user_id, project_id, provider, model),
        )
        chat = _chat(db, user_id, chat_id)
    logger.info("Agent chat created user_id=%s project_id=%s chat_id=%s", user_id, project_id, chat_id)
    return chat


def change_model(user_id: str, chat_id: str, provider: str, model: str) -> dict:
    with database(write=True) as db:
        _chat(db, user_id, chat_id)
        _require_model(db, user_id, provider, model)
        db.execute(
            "UPDATE studio_agent_chats SET provider = %s, model = %s WHERE user_id = %s AND id = %s",
            (provider, model, user_id, chat_id),
        )
        chat = _chat(db, user_id, chat_id)
    logger.info("Agent chat model changed user_id=%s chat_id=%s provider=%s", user_id, chat_id, provider)
    return chat


def history(user_id: str, chat_id: str, *, administrator: bool = False,
            project_id: str | None = None) -> tuple[dict, list[dict]]:
    with database() as db:
        chat = _chat(db, user_id, chat_id, administrator=administrator, project_id=project_id)
        rows = db.execute(
            f"""SELECT {TURN_COLUMNS}, ({IS_INTERRUPTED}) AS interrupted
                FROM studio_agent_turns WHERE chat_id = %s
                ORDER BY created_at DESC, id DESC LIMIT 100""",
            (chat_id,),
        ).fetchall()
    return chat, [_public_turn(row, chat_id) for row in reversed(rows)]


def _public_turn(row: dict, chat_id: str) -> dict:
    if row.pop("interrupted", False):
        row.update(status="failed", answer=ABANDONED)
    if evidence := row.pop("crop_evidence"):
        start = f"/api/agent/chats/{chat_id}/turns/{row['id']}/attachments"
        row["attachments"] = [
            {"href": f"{start}/{index}.jpg", "label": f"Crop {index + 1}"}
            for index in range(len(evidence["crops"]))
        ]
    return row


def turn_progress(user_id: str, chat_id: str, turn_id: str) -> dict:
    with database() as db:
        row = db.execute(
            f"""SELECT {TURN_COLUMNS}, ({IS_INTERRUPTED}) AS interrupted FROM studio_agent_turns
                WHERE user_id = %s AND chat_id = %s AND id = %s""",
            (user_id, chat_id, turn_id),
        ).fetchone()
    if row is None:
        raise Problem(404, "Request does not exist.")
    return _public_turn(row, chat_id)


def crop_attachment(user_id: str, chat_id: str, turn_id: str, index: int, *, administrator: bool = False):
    with database() as db:
        chat = _chat(db, user_id, chat_id, administrator=administrator)
        row = db.execute(
            """SELECT crop_evidence FROM studio_agent_turns
               WHERE chat_id = %s AND id = %s AND project_id = %s""",
            (chat_id, turn_id, chat["project_id"]),
        ).fetchone()
    evidence = row["crop_evidence"] if row else None
    if not evidence or not 0 <= index < len(evidence["crops"]):
        raise Problem(404, "Chat attachment does not exist.")
    return evidence, evidence["crops"][index]


def save_activity(user_id: str, chat_id: str, turn_id: str, activity: dict) -> None:
    try:
        with database(write=True) as db:
            db.execute(
                """UPDATE studio_agent_turns SET activity = %s
                   WHERE user_id = %s AND chat_id = %s AND id = %s AND status = 'running'""",
                (Jsonb(activity), user_id, chat_id, turn_id),
            )
    except psycopg.Error as error:
        logger.warning("Agent progress update failed user_id=%s chat_id=%s turn_id=%s sqlstate=%s",
                       user_id, chat_id, turn_id, error.sqlstate)


def begin(user_id: str, chat_id: str, turn_id: str, prompt: str, reasoning_effort: str = "",
          species_crops: dict | None = None):
    with database(write=True) as db:
        chat = _chat(db, user_id, chat_id)
        project_id, provider, model = chat["project_id"], chat["provider"], chat["model"]
        db.execute(
            f"""UPDATE studio_agent_turns SET status = 'failed', answer = %s
                WHERE user_id = %s AND {IS_INTERRUPTED}""",
            (ABANDONED, user_id),
        )
        previous = db.execute(
            f"SELECT chat_id, {TURN_COLUMNS} FROM studio_agent_turns WHERE user_id = %s AND id = %s",
            (user_id, turn_id),
        ).fetchone()
        if previous:
            selection = (previous["crop_evidence"] or {}).get("selection")
            if (previous.pop("chat_id"), previous["prompt"], selection) != (chat_id, prompt, species_crops):
                raise Problem(409, "That request ID has already been used.")
            return _public_turn(previous, chat_id), chat, None
        if reasoning_effort and reasoning_effort not in configuration.reasoning_efforts(provider, model):
            raise Problem(422, "This model does not support the selected thinking effort.")
        if db.execute(
            "SELECT 1 FROM studio_agent_turns WHERE user_id = %s AND status = 'running' LIMIT 1", (user_id,),
        ).fetchone():
            raise Problem(409, "An agent request is already in progress.")
        if used_today(db, user_id) >= configuration.daily_limit(db, user_id):
            raise Problem(429, "You have reached your daily agent request limit.")
        credentials = configuration.model_credentials(db, user_id, provider, model)
        round_limit = configuration.round_limit(db, provider, model)
        evidence = None
        if species_crops is not None:
            if db.execute("SELECT 1 FROM studio_agent_turns WHERE chat_id = %s LIMIT 1", (chat_id,)).fetchone():
                raise Problem(409, "Start a new chat for these species crops.")
            evidence = agent_species.resolve(db, project_id, species_crops)
        recent = db.execute(
            """SELECT prompt, answer, crop_evidence FROM studio_agent_turns
               WHERE chat_id = %s AND status = 'complete'
               ORDER BY created_at DESC, id DESC LIMIT 8""",
            (chat_id,),
        ).fetchall()
        db.execute(
            """UPDATE studio_agent_chats SET updated_at = statement_timestamp(),
               title = CASE WHEN NOT EXISTS (
                   SELECT 1 FROM studio_agent_turns WHERE chat_id = %s
               ) THEN %s ELSE title END WHERE id = %s""",
            (chat_id, " ".join(prompt.split())[:72], chat_id),
        )
        row = db.execute(
            f"""INSERT INTO studio_agent_turns (user_id, id, project_id, chat_id, provider, model, prompt, status, crop_evidence)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'running', %s) RETURNING {TURN_COLUMNS}""",
            (user_id, turn_id, project_id, chat_id, provider, model, prompt, Jsonb(evidence) if evidence else None),
        ).fetchone()
        chat = _chat(db, user_id, chat_id)
    logger.info("Agent request reserved user_id=%s project_id=%s chat_id=%s turn_id=%s provider=%s",
                user_id, project_id, chat_id, turn_id, provider)
    return _public_turn(row, chat_id), chat, (credentials, list(reversed(recent)), round_limit, evidence)


def finish(user_id: str, chat_id: str, turn_id: str, status: str, answer: str, citations: list[dict]):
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
        chat = _chat(db, user_id, chat_id)
    logger.info("Agent request finished user_id=%s turn_id=%s status=%s", user_id, turn_id, row["status"])
    return _public_turn(row, chat_id), chat
