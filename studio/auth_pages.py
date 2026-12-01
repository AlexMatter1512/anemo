"""Self-contained authentication and team settings pages."""

from datetime import UTC, datetime
from html import escape

from fastapi.responses import HTMLResponse

from agent_configuration import MAX_DAILY_LIMIT, PROVIDERS


STYLE = """
    :root {
        color-scheme: light;
        --background: #f7f8fa;
        --card: #fff;
        --text: #17191f;
        --muted: #545a66;
        --border: #d7dbe2;
        --primary: #2c4ac9;
        --button-text: #fff;
        --error: #9c2528;
        --error-background: #fff1f1;
    }
    @media (prefers-color-scheme: dark) {
        :root {
            color-scheme: dark;
            --background: #141518;
            --card: #1d1f24;
            --text: #f4f5f8;
            --muted: #bcc1cd;
            --border: #474c58;
            --primary: #9dafff;
            --button-text: #161a2b;
            --error: #ffb6ba;
            --error-background: #381e24;
        }
    }
    * { box-sizing: border-box; }
    body {
        display: grid;
        place-items: center;
        min-height: 100vh;
        min-height: 100svh;
        margin: 0;
        padding: 1.25rem;
        background: var(--background);
        color: var(--text);
        font: 1rem/1.5 system-ui, sans-serif;
    }
    main {
        width: min(100%, 27rem);
        padding: clamp(1.25rem, 5vw, 2rem);
        border: 1px solid var(--border);
        border-radius: .875rem;
        background: var(--card);
    }
    main.wide { width: min(100%, 56rem); }
    h1 { margin: .5rem 0 0; font-size: 1.5rem; line-height: 1.25; }
    p { margin: .65rem 0 0; color: var(--muted); }
    .brand { margin: 0; color: var(--primary); font-weight: 650; }
    .error {
        padding: .65rem .75rem;
        border-radius: .5rem;
        color: var(--error);
        background: var(--error-background);
    }
    form { display: grid; gap: 1rem; margin-top: 1.25rem; }
    label { display: block; font-size: .92rem; font-weight: 600; }
    input, button { font: inherit; border-radius: .5rem; }
    input:not([type=hidden], [type=checkbox]) {
        width: 100%;
        min-height: 2.75rem;
        margin-top: .3rem;
        padding: .45rem .65rem;
        border: 1px solid var(--border);
        color: var(--text);
        background: var(--card);
    }
    .hint { margin-top: .25rem; font-size: .85rem; }
    form[hidden] { display: none; }
    .invitation-fields { display: grid; gap: .75rem; margin-top: 1rem; }
    .team-member {
        margin-top: 1.25rem;
        padding: 1rem;
        border: 1px solid var(--border);
        border-radius: .75rem;
    }
    .team-member h2 { margin: 0; font-size: 1.15rem; overflow-wrap: anywhere; }
    .team-member h3 { margin: .75rem 0 .25rem; font-size: 1rem; }
    .team-member details { margin-top: .75rem; }
    .team-member details summary { cursor: pointer; }
    .team-member ul { margin: 0; padding-left: 1.25rem; overflow-wrap: anywhere; }
    fieldset { margin: 0; padding: .5rem .75rem .75rem; min-width: 0; border: 1px solid var(--border); }
    fieldset label { display: flex; align-items: baseline; gap: .45rem; overflow-wrap: anywhere; }
    fieldset input { flex: 0 0 auto; }
    button {
        min-height: 2.75rem;
        padding: .45rem .75rem;
        border: 1px solid transparent;
        color: var(--button-text);
        background: var(--primary);
        font-weight: 650;
        cursor: pointer;
    }
    a { color: var(--primary); }
    :focus-visible { outline: 2px solid var(--primary); outline-offset: 3px; }
"""

SIGNUP_SCRIPT = """(() => {
    const token = window.location.hash.slice(1);
    if (!token) return;
    window.history.replaceState(null, '', window.location.pathname + window.location.search);
    if (!/^[A-Za-z0-9_-]{43}$/.test(token)) return;
    const form = document.getElementById('invitation-form');
    document.getElementById('invite-token').value = token;
    form.hidden = true;
    document.getElementById('invitation-progress').hidden = false;
    form.requestSubmit();
})();"""


def _page(
    title: str,
    description: str,
    content: str,
    *,
    error: str = "",
    status_code: int = 200,
    wide: bool = False,
) -> HTMLResponse:
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
    main_class = ' class="wide"' if wide else ""
    return HTMLResponse(
        f"""<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{escape(title)} | Anemo Studio</title>
    <style>{STYLE}</style>
</head>
<body>
    <main{main_class}>
        <p class="brand">Anemo Studio</p>
        <h1>{escape(title)}</h1>
        <p>{escape(description)}</p>
        {alert}
        {content}
    </main>
</body>
</html>""",
        status_code=status_code,
    )


def setup_page(error: str = "", *, status_code: int = 200) -> HTMLResponse:
    return _page(
        "Set up Anemo Studio",
        "Enter the setup token from the Studio API startup logs.",
        """<form method="post" action="/auth/setup">
    <div>
        <label for="token">Setup token</label>
        <input id="token" name="token" type="password" autocomplete="off" required>
    </div>
    <button type="submit">Continue</button>
</form>""",
        error=error,
        status_code=status_code,
    )


def _new_account_form(action: str) -> str:
    return f"""<form method="post" action="{action}">
    <div>
        <label for="username">Username</label>
        <input id="username" name="username" autocomplete="username" autocapitalize="none"
               spellcheck="false" pattern="[A-Za-z0-9._\\-]{{3,64}}" minlength="3" maxlength="64"
               aria-describedby="username-hint" required>
        <p id="username-hint" class="hint">Use 3–64 letters, numbers, dots, underscores or hyphens.</p>
    </div>
    <div>
        <label for="password">Password</label>
        <input id="password" name="password" type="password" autocomplete="new-password"
               minlength="12" maxlength="256" aria-describedby="password-hint" required>
        <p id="password-hint" class="hint">Use at least 12 characters.</p>
    </div>
    <button type="submit">Create account</button>
</form>"""


def admin_page(error: str = "", *, status_code: int = 200) -> HTMLResponse:
    return _page(
        "Create the administrator account",
        "Choose a username and password to sign in to Studio.",
        _new_account_form("/auth/setup/admin"),
        error=error,
        status_code=status_code,
    )


def signup_page(error: str = "", *, status_code: int = 200) -> HTMLResponse:
    return _page(
        "Join Anemo Studio",
        "Enter the invite token from your administrator.",
        f"""<form id="invitation-form" method="post" action="/signup">
    <div>
        <label for="invite-token">Invite token</label>
        <input id="invite-token" name="token" type="password" autocomplete="off" required>
    </div>
    <button type="submit">Continue</button>
</form>
<p id="invitation-progress" role="status" hidden>Checking your invitation…</p>
<script>{SIGNUP_SCRIPT}</script>""",
        error=error,
        status_code=status_code,
    )


def signup_credentials_page(error: str = "", *, status_code: int = 200) -> HTMLResponse:
    return _page(
        "Create your account",
        "Choose a username and password to sign in to Studio.",
        _new_account_form("/signup/credentials"),
        error=error,
        status_code=status_code,
    )


def login_page(error: str = "", *, status_code: int = 200, next_path: str = "/") -> HTMLResponse:
    return _page(
        "Sign in",
        "Enter your Studio username and password.",
        f"""<form method="post" action="/auth/login">
    <input type="hidden" name="next" value="{escape(next_path, quote=True)}">
    <div>
        <label for="username">Username</label>
        <input id="username" name="username" autocomplete="username" autocapitalize="none"
               spellcheck="false" maxlength="64" required>
    </div>
    <div>
        <label for="password">Password</label>
        <input id="password" name="password" type="password" autocomplete="current-password"
               maxlength="256" required>
    </div>
    <button type="submit">Sign in</button>
</form>""",
        error=error,
        status_code=status_code,
    )


def settings_page(username: str, *, can_manage_team: bool) -> HTMLResponse:
    pages = ""
    if can_manage_team:
        pages = """<nav aria-label="Settings pages">
    <ul>
        <li><a href="/settings/agent">Agent providers</a></li>
        <li><a href="/settings/team">Team</a></li>
    </ul>
</nav>"""

    return _page(
        "Settings",
        f"You are signed in as {username}.",
        f"""{pages}
<form method="post" action="/auth/logout">
    <button type="submit">Sign out</button>
</form>
<p><a href="/">Back to projects</a></p>""",
    )


def _activity_date(value: datetime | str | None) -> str:
    if not value:
        return "Date unavailable"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return escape(value)
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _team_member(member: dict, models: list[dict]) -> str:
    user_id = escape(member["id"], quote=True)
    choices = []
    for model in models:
        provider, model_id = model["provider"], model["model"]
        checked = " checked" if (provider, model_id) in member["enabled_models"] else ""
        option = escape(f"{provider}:{model_id}", quote=True)
        label = escape(f"{PROVIDERS[provider]} · {model_id}")
        choices.append(
            f'<label><input type="checkbox" name="model" value="{option}"{checked}> <span>{label}</span></label>'
        )
    fields = f"<fieldset><legend>Allowed models</legend>{''.join(choices)}</fieldset>" if choices else ""
    jobs = "".join(
        f'<li>{escape(job["kind"].replace("_", " "))} · {escape(job["status"])} · '
        f'{escape(job["project"] or "No project")} · {_activity_date(job["created_at"])}</li>'
        for job in member["jobs"]
    ) or "<li>No recent video jobs</li>"
    turns = "".join(
        f'<li>{escape(PROVIDERS.get(turn["provider"], turn["provider"]))} · {escape(turn["model"])} · '
        f'{escape(turn["status"])} · {escape(turn["project"])} · {_activity_date(turn["created_at"])}</li>'
        for turn in member["turns"]
    ) or "<li>No recent agent requests</li>"
    return f"""<section class="team-member">
    <h2>{escape(member["username"])}</h2>
    <p>{escape(member["role"].capitalize())} · {member["job_count"]} video jobs ·
        {member["used_today"]} agent requests today</p>
    <details>
        <summary>Recent work</summary>
        <h3>Video jobs</h3>
        <ul>{jobs}</ul>
        <h3>Agent requests</h3>
        <ul>{turns}</ul>
    </details>
    <form method="post" action="/settings/team/{user_id}">
        <div>
            <label for="limit-{user_id}">Agent requests per day</label>
            <input id="limit-{user_id}" name="daily_limit" type="number" min="0" max="{MAX_DAILY_LIMIT}"
                   step="1" value="{member["daily_limit"]}" required>
        </div>
        {fields}
        <button type="submit">Save access</button>
    </form>
</section>"""


def team_settings_page(
    *,
    members: list[dict],
    models: list[dict],
    legacy_jobs: int,
    invite_url: str = "",
    invite_token: str = "",
    error: str = "",
    status_code: int = 200,
) -> HTMLResponse:
    fields = ""
    if invite_url and invite_token:
        fields = f"""<div class="invitation-fields">
    <div>
        <label for="invite-link">Invite link</label>
        <input id="invite-link" type="url" value="{escape(invite_url, quote=True)}" readonly>
    </div>
    <div>
        <label for="invite-token">Invite token</label>
        <input id="invite-token" value="{escape(invite_token, quote=True)}" readonly>
    </div>
</div>"""

    sections = "".join(_team_member(member, models) for member in members)
    history = f"<p>{legacy_jobs} older video jobs have no recorded user.</p>" if legacy_jobs else ""
    return _page(
        "Team",
        "Manage invitations, activity, and agent access.",
        f"""<p>Each invitation expires after 24 hours and creates one account.</p>
<form method="post" action="/auth/invitations">
    <button type="submit">Create invitation</button>
</form>
{fields}
<p>Models from <a href="/settings/agent">Agent providers</a> need to be enabled per user. Daily limits reset at midnight UTC.</p>
{sections}
{history}
<p><a href="/settings">Back to settings</a></p>""",
        error=error,
        status_code=status_code,
        wide=True,
    )
