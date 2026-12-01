"""Self-contained pages for signing in to Studio."""

from html import escape

from fastapi.responses import HTMLResponse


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
    input:not([type=hidden]) {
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
    .invitation {
        margin-top: 1.25rem;
        padding-top: 1rem;
        border-top: 1px solid var(--border);
    }
    .invitation h2 { margin: 0; font-size: 1.125rem; }
    .invitation-fields { display: grid; gap: .75rem; margin-top: 1rem; }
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
) -> HTMLResponse:
    alert = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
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
    <main>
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


def account_page(
    username: str,
    *,
    can_invite: bool = False,
    invite_url: str = "",
    invite_token: str = "",
) -> HTMLResponse:
    invitation = ""
    if can_invite:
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
        invitation = f"""<section class="invitation" aria-labelledby="invitation-heading">
    <h2 id="invitation-heading">Invite someone</h2>
    <p>Each invitation expires after 24 hours and creates one account.</p>
    <form method="post" action="/auth/invitations">
        <button type="submit">Create invitation</button>
    </form>
    {fields}
</section>"""

    return _page(
        "Your account",
        f"You are signed in as {username}.",
        f"""{invitation}
<form method="post" action="/auth/logout">
    <button type="submit">Sign out</button>
</form>
<p><a href="/">Back to projects</a></p>""",
    )
