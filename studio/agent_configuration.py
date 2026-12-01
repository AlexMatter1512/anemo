"""Provider credentials and model access for the video agent."""

import logging
import os
import re

from cryptography.fernet import Fernet, InvalidToken

from anemo_domain.store import Problem, database

log = logging.getLogger(__name__)

PROVIDERS = {"openai": "OpenAI", "gemini": "Gemini"}
DEFAULT_DAILY_LIMIT = 20
MAX_DAILY_LIMIT = 10_000
MAX_MODELS = 32
MAX_MODEL_LENGTH = 120
MAX_PROMPT_LENGTH = 8000
MAX_KEY_LENGTH = 2048
DEFAULT_ROUND_LIMIT = 5
MAX_ROUND_LIMIT = 12
MODEL_ID = re.compile(rf"[A-Za-z0-9][A-Za-z0-9/.:_-]{{0,{MAX_MODEL_LENGTH - 1}}}")
API_KEY = re.compile(r"[!-~]{1,2048}")
ENCRYPTION_KEY_ENV = "STUDIO_AGENT_ENCRYPTION_KEY"


def initialize_agent_configuration() -> None:
    with database(write=True) as db:
        db.execute(f"""
            CREATE TABLE IF NOT EXISTS studio_agent_settings (
                singleton BOOLEAN PRIMARY KEY DEFAULT true CHECK (singleton),
                system_prompt TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS studio_agent_providers (
                provider TEXT PRIMARY KEY CHECK (provider IN ('openai', 'gemini')),
                encrypted_api_key BYTEA
            );
            CREATE TABLE IF NOT EXISTS studio_agent_models (
                provider TEXT NOT NULL REFERENCES studio_agent_providers(provider) ON DELETE CASCADE,
                model TEXT NOT NULL,
                PRIMARY KEY (provider, model)
            );
            CREATE TABLE IF NOT EXISTS studio_agent_user_limits (
                user_id TEXT PRIMARY KEY REFERENCES studio_users(id) ON DELETE CASCADE,
                daily_limit INTEGER NOT NULL CHECK (daily_limit BETWEEN 0 AND 10000)
            );
            ALTER TABLE studio_agent_models ADD COLUMN IF NOT EXISTS round_limit INTEGER
                NOT NULL DEFAULT {DEFAULT_ROUND_LIMIT} CHECK (round_limit BETWEEN 1 AND {MAX_ROUND_LIMIT});
            CREATE TABLE IF NOT EXISTS studio_agent_user_models (
                user_id TEXT NOT NULL REFERENCES studio_users(id) ON DELETE CASCADE,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                PRIMARY KEY (user_id, provider, model),
                FOREIGN KEY (provider, model) REFERENCES studio_agent_models(provider, model) ON DELETE CASCADE
            );
        """)


def _cipher() -> Fernet:
    try:
        return Fernet(os.environ.get(ENCRYPTION_KEY_ENV, "").encode("ascii"))
    except ValueError:
        raise Problem(503, f"Set {ENCRYPTION_KEY_ENV} to a valid Fernet key on Studio before using provider API keys.") from None


def encryption_ready() -> bool:
    try:
        _cipher()
    except Problem:
        return False
    return True


def system_prompt(db) -> str:
    row = db.execute("SELECT system_prompt FROM studio_agent_settings WHERE singleton").fetchone()
    return row["system_prompt"] if row is not None else ""


def provider_settings(db) -> dict:
    providers = {
        provider: {"has_key": False, "models": [], "round_limits": {}} for provider in PROVIDERS
    }
    configured = db.execute("""
        SELECT p.provider, p.encrypted_api_key IS NOT NULL AS has_key, m.model, m.round_limit
        FROM studio_agent_providers AS p
        LEFT JOIN studio_agent_models AS m USING (provider)
        ORDER BY p.provider, m.model
    """).fetchall()
    for row in configured:
        value = providers[row["provider"]]
        value["has_key"] = row["has_key"]
        if row["model"] is not None:
            value["models"].append(row["model"])
            value["round_limits"][row["model"]] = row["round_limit"]
    return providers


def save_system_prompt(actor_id: str, prompt: str) -> None:
    prompt = prompt.strip()
    if len(prompt) > MAX_PROMPT_LENGTH or "\x00" in prompt:
        raise Problem(422, f"Use up to {MAX_PROMPT_LENGTH} characters for the system prompt.")
    with database(write=True) as db:
        db.execute("""
            INSERT INTO studio_agent_settings (system_prompt) VALUES (%s)
            ON CONFLICT (singleton) DO UPDATE SET system_prompt = EXCLUDED.system_prompt
        """, (prompt,))
    log.info("Agent prompt saved user_id=%s", actor_id)


def prepare_provider_key(api_key: str) -> tuple[str, bytes]:
    api_key = api_key.strip()
    if not API_KEY.fullmatch(api_key):
        raise Problem(422, "Enter a valid API key without spaces.")
    return api_key, _cipher().encrypt(api_key.encode("ascii"))


def _decrypt_provider_key(encrypted_key: bytes) -> str:
    try:
        return _cipher().decrypt(encrypted_key).decode("ascii")
    except (InvalidToken, UnicodeDecodeError):
        raise Problem(503, "The saved API key cannot be decrypted. Replace it in Agent providers.") from None


def provider_key(db, provider: str) -> str:
    row = db.execute("""
        SELECT encrypted_api_key FROM studio_agent_providers
        WHERE provider = %s AND encrypted_api_key IS NOT NULL
    """, (provider,)).fetchone()
    if row is None:
        raise Problem(409, "Save an API key to list available models.")
    return _decrypt_provider_key(row["encrypted_api_key"])


def save_provider_key(actor_id: str, provider: str, encrypted_key: bytes) -> None:
    with database(write=True) as db:
        db.execute("""
            INSERT INTO studio_agent_providers (provider, encrypted_api_key) VALUES (%s, %s)
            ON CONFLICT (provider) DO UPDATE SET encrypted_api_key = EXCLUDED.encrypted_api_key
        """, (provider, encrypted_key))
    log.info("Agent provider key saved user_id=%s provider=%s", actor_id, provider)


def saved_provider_models(db, provider: str) -> set[str]:
    rows = db.execute("SELECT model FROM studio_agent_models WHERE provider = %s", (provider,)).fetchall()
    return {row["model"] for row in rows}


def save_provider_models(
    actor_id: str, provider: str, models: set[str], *, previous: set[str], verified_key: str | None,
    round_limits: dict[str, int] | None = None,
) -> None:
    if round_limits and not round_limits.keys() <= models:
        raise Problem(422, "Set round limits only for selected models.")
    model_ids = sorted(models)
    with database(write=True) as db:
        if saved_provider_models(db, provider) != previous:
            raise Problem(409, "The selected models changed. Reload Agent providers and try again.")
        if verified_key is not None and provider_key(db, provider) != verified_key:
            raise Problem(409, "The provider key changed. Refresh the model list and try again.")
        db.execute("""
            DELETE FROM studio_agent_models WHERE provider = %s AND NOT (model = ANY(%s::text[]))
        """, (provider, model_ids))
        db.execute("""
            INSERT INTO studio_agent_models (provider, model)
            SELECT %s, unnest(%s::text[]) ON CONFLICT DO NOTHING
        """, (provider, model_ids))
        if round_limits:
            db.execute("""
                UPDATE studio_agent_models AS m SET round_limit = limits.round_limit
                FROM unnest(%s::text[], %s::int[]) AS limits(model, round_limit)
                WHERE m.provider = %s AND m.model = limits.model
            """, (list(round_limits), list(round_limits.values()), provider))
    log.info("Agent provider models saved user_id=%s provider=%s models=%d", actor_id, provider, len(model_ids))


def remove_provider_key(actor_id: str, provider: str) -> None:
    if provider not in PROVIDERS:
        raise Problem(422, "Choose OpenAI or Gemini.")
    with database(write=True) as db:
        db.execute("UPDATE studio_agent_providers SET encrypted_api_key = NULL WHERE provider = %s", (provider,))
    log.info("Agent provider key removed user_id=%s provider=%s", actor_id, provider)


def available_models(db) -> list[dict[str, str]]:
    return db.execute("""
        SELECT m.provider, m.model FROM studio_agent_models AS m
        JOIN studio_agent_providers AS p USING (provider)
        WHERE p.encrypted_api_key IS NOT NULL ORDER BY m.provider, m.model
    """).fetchall()


def allowed_models(db, user_id: str) -> list[dict[str, str]]:
    return db.execute("""
        SELECT u.provider, u.model FROM studio_agent_user_models AS u
        JOIN studio_agent_providers AS p USING (provider)
        WHERE u.user_id = %s AND p.encrypted_api_key IS NOT NULL ORDER BY u.provider, u.model
    """, (user_id,)).fetchall()


def reasoning_efforts(provider: str, model: str) -> list[str]:
    model = model.removeprefix("models/")
    if provider == "gemini":
        if model.startswith("gemini-2.5") and not any(
            variant in model for variant in ("image", "tts", "audio")
        ):
            return ["low", "medium", "high"]
        if re.match(r"gemini-3(?:\.\d+)?-pro(?:-|$)", model):
            return ["low", "high"]
        if re.match(r"gemini-(?:3(?:\.\d+)?|4)-(?:flash|neon|hydrogen)(?:-|$)", model) and not any(
            variant in model for variant in ("image", "tts", "audio")
        ):
            return ["low", "medium", "high"]
    if provider == "openai":
        if model in {"o1", "o1-2024-12-17", "o3", "o4-mini"} or re.match(r"(?:o3|o4-mini)-\d", model):
            return ["low", "medium", "high"]
        if re.match(r"gpt-[56](?:[.\-]|$)", model) and not any(
            variant in model for variant in ("chat", "pro", "audio")
        ):
            return ["low", "medium", "high"]
    return []


def daily_limit(db, user_id: str) -> int:
    row = db.execute("SELECT daily_limit FROM studio_agent_user_limits WHERE user_id = %s", (user_id,)).fetchone()
    return row["daily_limit"] if row is not None else DEFAULT_DAILY_LIMIT


def save_user_policy(db, user_id: str, daily_limit: int, enabled_models: set[tuple[str, str]]) -> None:
    if not 0 <= daily_limit <= MAX_DAILY_LIMIT:
        raise Problem(422, f"Enter a daily limit between 0 and {MAX_DAILY_LIMIT}.")
    if not db.execute("SELECT 1 FROM studio_users WHERE id = %s", (user_id,)).fetchone():
        raise Problem(404, "Team member not found.")
    configured_models = {(row["provider"], row["model"]) for row in available_models(db)}
    if not enabled_models <= configured_models:
        raise Problem(422, "The provider models have changed. Refresh Team and try again.")

    db.execute("""
        INSERT INTO studio_agent_user_limits (user_id, daily_limit) VALUES (%s, %s)
        ON CONFLICT (user_id) DO UPDATE SET daily_limit = EXCLUDED.daily_limit
    """, (user_id, daily_limit))
    db.execute("""
        DELETE FROM studio_agent_user_models AS u USING studio_agent_providers AS p
        WHERE u.user_id = %s AND u.provider = p.provider AND p.encrypted_api_key IS NOT NULL
    """, (user_id,))
    if enabled_models:
        providers, models = zip(*sorted(enabled_models))
        db.execute("""
            INSERT INTO studio_agent_user_models (user_id, provider, model)
            SELECT %s, provider, model FROM unnest(%s::text[], %s::text[]) AS choice(provider, model)
        """, (user_id, list(providers), list(models)))


def model_credentials(db, user_id: str, provider: str, model: str) -> tuple[str, str]:
    row = db.execute("""
        SELECT p.encrypted_api_key FROM studio_agent_user_models AS u
        JOIN studio_agent_providers AS p USING (provider)
        WHERE u.user_id = %s AND u.provider = %s AND u.model = %s AND p.encrypted_api_key IS NOT NULL
    """, (user_id, provider, model)).fetchone()
    if row is None:
        raise Problem(403, "That model is not enabled for your account.")
    return _decrypt_provider_key(row["encrypted_api_key"]), system_prompt(db)


def round_limit(db, provider: str, model: str) -> int:
    row = db.execute(
        "SELECT round_limit FROM studio_agent_models WHERE provider = %s AND model = %s",
        (provider, model),
    ).fetchone()
    return row["round_limit"]
