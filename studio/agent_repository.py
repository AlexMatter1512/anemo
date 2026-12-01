"""Persist project chats and reserve quota before calling a model."""

import logging

from anemo_domain.store import Problem, database, uid
from psycopg.types.json import Jsonb

import agent_configuration as configuration

logger = logging.getLogger(__name__)
ABANDONED = "The request was interrupted. You can try again."
TURN_COLUMNS = "id, provider, model, prompt, answer, citations, status, created_at"
CHAT_COLUMNS = """c.id, c.project_id, p.name AS project_name, c.title, c.provider,
                  c.model, c.created_at, c.updated_at"""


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


def _require_project(db, project_id: str) -> None:
    if not db.execute("SELECT 1 FROM projects WHERE id = %s", (project_id,)).fetchone():
        raise Problem(404, "Project does not exist.")


def _chat(db, user_id: str, chat_id: str) -> dict:
    chat = db.execute(
        f"""SELECT {CHAT_COLUMNS} FROM studio_agent_chats AS c JOIN projects AS p ON p.id = c.project_id
            WHERE c.user_id = %s AND c.id = %s""",
        (user_id, chat_id),
    ).fetchone()
    if chat is None:
        raise Problem(404, "Chat does not exist.")
    return chat


def _require_model(db, user_id: str, provider: str, model: str) -> None:
    if {"provider": provider, "model": model} not in configuration.allowed_models(db, user_id):
        raise Problem(403, "That model is not enabled for your account.")


def list_chats(user_id: str) -> list[dict]:
    with database() as db:
        return db.execute(
            f"""SELECT {CHAT_COLUMNS} FROM studio_agent_chats AS c JOIN projects AS p ON p.id = c.project_id
                WHERE c.user_id = %s ORDER BY c.updated_at DESC, c.id DESC""", (user_id,),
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


def history(user_id: str, chat_id: str) -> tuple[dict, list[dict]]:
    with database() as db:
        chat = _chat(db, user_id, chat_id)
        rows = db.execute(
            f"""SELECT {TURN_COLUMNS}, (
                    status = 'running' AND created_at <= statement_timestamp() - INTERVAL '5 minutes'
                ) AS interrupted
                FROM studio_agent_turns WHERE chat_id = %s
                ORDER BY created_at DESC, id DESC LIMIT 100""",
            (chat_id,),
        ).fetchall()
    for row in rows:
        if row.pop("interrupted"):
            row.update(status="failed", answer=ABANDONED)
    return chat, list(reversed(rows))


def begin(user_id: str, chat_id: str, turn_id: str, prompt: str):
    with database(write=True) as db:
        chat = _chat(db, user_id, chat_id)
        project_id, provider, model = chat["project_id"], chat["provider"], chat["model"]
        db.execute(
            """UPDATE studio_agent_turns SET status = 'failed', answer = %s
               WHERE user_id = %s AND status = 'running'
                 AND created_at <= statement_timestamp() - INTERVAL '5 minutes'""",
            (ABANDONED, user_id),
        )
        previous = db.execute(
            f"SELECT chat_id, {TURN_COLUMNS} FROM studio_agent_turns WHERE user_id = %s AND id = %s",
            (user_id, turn_id),
        ).fetchone()
        if previous:
            if (previous.pop("chat_id"), previous["prompt"]) != (chat_id, prompt):
                raise Problem(409, "That request ID has already been used.")
            return previous, chat, None
        if db.execute(
            "SELECT 1 FROM studio_agent_turns WHERE user_id = %s AND status = 'running' LIMIT 1", (user_id,),
        ).fetchone():
            raise Problem(409, "An agent request is already in progress.")
        if used_today(db, user_id) >= configuration.daily_limit(db, user_id):
            raise Problem(429, "You have reached your daily agent request limit.")
        credentials = configuration.model_credentials(db, user_id, provider, model)
        recent = db.execute(
            """SELECT prompt, answer FROM studio_agent_turns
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
            f"""INSERT INTO studio_agent_turns (user_id, id, project_id, chat_id, provider, model, prompt, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, 'running') RETURNING {TURN_COLUMNS}""",
            (user_id, turn_id, project_id, chat_id, provider, model, prompt),
        ).fetchone()
        chat = _chat(db, user_id, chat_id)
    logger.info("Agent request reserved user_id=%s project_id=%s chat_id=%s turn_id=%s provider=%s",
                user_id, project_id, chat_id, turn_id, provider)
    return row, chat, (credentials, list(reversed(recent)))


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
    return row, chat
