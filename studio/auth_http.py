"""Gate the Studio HTTP app and serve its authentication forms."""

import base64
import hashlib
import logging
import os
from collections import OrderedDict
from time import monotonic
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import psycopg
from anemo_domain.store import Problem
from anyio import CapacityLimiter
from anyio.to_thread import run_sync
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send

import auth_pages
import auth_repository as accounts
import team_repository

router = APIRouter(prefix="/auth", include_in_schema=False)
settings_router = APIRouter(prefix="/settings", include_in_schema=False)
signup_router = APIRouter(include_in_schema=False)
log = logging.getLogger(__name__)

SIGNUP_PATH = "/signup"
SIGNUP_CREDENTIALS_PATH = "/signup/credentials"
AUTH_FORMS = {
    "/auth/setup", "/auth/setup/admin", "/auth/login", SIGNUP_PATH, SIGNUP_CREDENTIALS_PATH,
}
PUBLIC_REQUESTS = {
    (method, path) for method in ("GET", "POST") for path in AUTH_FORMS
} | {("GET", "/service-worker.js")}
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
SETUP_COOKIE_PATH = "/auth/setup/admin"
AUTH_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
SIGNUP_SCRIPT_HASH = base64.b64encode(hashlib.sha256(auth_pages.SIGNUP_SCRIPT.encode()).digest()).decode()
SIGNUP_CSP = f"{AUTH_CSP}; script-src 'sha256-{SIGNUP_SCRIPT_HASH}'"
SIGNUP_COOKIE = "anemo-invitation"
RETIRED_SERVICE_WORKER = """
self.addEventListener('install', (event) => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', (event) => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(names.filter((name) => name.startsWith('anemo-shell-')).map((name) => caches.delete(name)));
        await self.clients.claim();
        await self.registration.unregister();
    })());
});
"""


def _origin(request: Request) -> str:
    return os.environ.get("STUDIO_PUBLIC_ORIGIN") or f"{request.url.scheme}://{request.url.netloc}"


def _secure_cookie(request: Request) -> bool:
    origin = urlsplit(_origin(request))
    return origin.scheme == "https" or origin.hostname not in LOOPBACK


def _session_cookie(request: Request) -> str:
    return "__Host-anemo-session" if _secure_cookie(request) else "anemo-session"


def _set_cookie(response: Response, request: Request, name: str, token: str, *, age: int, path: str = "/") -> None:
    response.set_cookie(name, token, max_age=age, path=path, httponly=True,
                        secure=_secure_cookie(request), samesite="lax")


def _clear_cookie(response: Response, request: Request, name: str, *, path: str = "/") -> None:
    response.delete_cookie(name, path=path, httponly=True, secure=_secure_cookie(request), samesite="lax")


def _next_path(value: str) -> str:
    decoded = unquote(value)
    if (len(value) > 2048 or not decoded.startswith("/") or decoded.startswith("//")
            or "\\" in decoded or any(ord(char) < 32 or ord(char) == 127 for char in decoded)):
        return "/"
    if not value.startswith("/"):
        return "/"
    return value


def _redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303)


def _signed_in_response(request: Request, session: str, *, location: str = "/") -> RedirectResponse:
    response = _redirect(location)
    _set_cookie(response, request, _session_cookie(request), session, age=accounts.SESSION_MAX_AGE)
    return response


def _login_location(request: Request) -> str:
    next_path = _next_path(f"{request.url.path}?{request.url.query}" if request.url.query else request.url.path)
    return "/auth/login?" + urlencode({"next": next_path}) if next_path != "/" else "/auth/login"


def _navigation(request: Request) -> bool:
    path = request.url.path
    return (
        request.method == "GET"
        and path != "/api" and not path.startswith("/api/")
        and ("text/html" in request.headers.get("accept", "") or request.headers.get("sec-fetch-mode") == "navigate")
    )


async def _form_fields(request: Request, *, max_bytes: int, max_fields: int) -> list[tuple[str, str]]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip() != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Submit the authentication form.")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > max_bytes:
            raise HTTPException(413, "The form is too large.")
        body.extend(chunk)
    try:
        return parse_qsl(body.decode("utf-8"), keep_blank_values=True, max_num_fields=max_fields, errors="strict")
    except ValueError:
        raise HTTPException(400, "The authentication form is invalid.") from None


async def _form(request: Request) -> dict[str, str]:
    return dict(await _form_fields(request, max_bytes=4096, max_fields=4))


class AuthGate:
    def __init__(self, app: ASGIApp):
        self.app = app
        self.attempts: OrderedDict[str, tuple[int, int]] = OrderedDict()
        self.password_checks = CapacityLimiter(4)

    def _limit_attempts(self, request: Request) -> bool:
        source = request.client.host if request.client else ""
        minute = int(monotonic() // 60)
        previous, count = self.attempts.pop(source, (minute, 0))
        count = count + 1 if previous == minute else 1
        self.attempts[source] = (minute, count)
        if len(self.attempts) > 1024:
            self.attempts.popitem(last=False)
        return count > 20

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        path = scope["path"]
        method = scope["method"]
        origin = _origin(request)
        auth_path = path.startswith(("/auth/", "/settings/")) or path in (
            "/settings", SIGNUP_PATH, SIGNUP_CREDENTIALS_PATH,
        )

        async def send_private(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "private, no-store"
                if auth_path:
                    # Preserve Origin on same-origin form submissions for the check below.
                    headers["Referrer-Policy"] = "same-origin"
                    headers["Content-Security-Policy"] = SIGNUP_CSP if path == SIGNUP_PATH else AUTH_CSP
            await send(message)

        if auth_path and not origin.startswith("https://") and _secure_cookie(request):
            await PlainTextResponse("Use HTTPS to sign in to Anemo Studio.", status_code=403)(
                scope, receive, send_private)
            return

        try:
            if (method, path) not in PUBLIC_REQUESTS:
                token = request.cookies.get(_session_cookie(request), "")
                user = await run_in_threadpool(accounts.get_user, token) if token else None
                if user is None:
                    response = await self._sign_in_response(request)
                    await response(scope, receive, send_private)
                    return
                request.state.user = user
        except psycopg.Error as error:
            log.warning("Studio session check failed sqlstate=%s", error.sqlstate)
            await JSONResponse({"detail": "Authentication is temporarily unavailable."}, status_code=503)(
                scope, receive, send_private)
            return

        if method not in READ_METHODS and request.headers.get("origin") != origin:
            await JSONResponse({"detail": "A same-origin request is required."}, status_code=403)(
                scope, receive, send_private)
            return

        if method == "POST" and path in AUTH_FORMS:
            if self._limit_attempts(request):
                await JSONResponse({"detail": "Too many attempts. Try again in a minute."}, status_code=429,
                                   headers={"Retry-After": "60"})(scope, receive, send_private)
                return
            request.state.password_checks = self.password_checks

        await self.app(scope, receive, send_private)

    @staticmethod
    async def _sign_in_response(request: Request) -> Response:
        if not _navigation(request):
            return JSONResponse({"detail": "Sign in to access Anemo Studio."}, status_code=401)
        if await run_in_threadpool(accounts.bootstrap_required):
            return _redirect("/auth/setup")
        return _redirect(_login_location(request))


@router.get("/setup")
async def setup():
    if not await run_in_threadpool(accounts.bootstrap_required):
        return _redirect("/auth/login")
    return auth_pages.setup_page()


@router.post("/setup")
async def verify_setup(request: Request):
    if not await run_in_threadpool(accounts.bootstrap_required):
        return _redirect("/auth/login")
    token = (await _form(request)).get("token", "").strip()
    if not await run_in_threadpool(accounts.validate_setup_token, token):
        log.info("Studio setup token rejected")
        return auth_pages.setup_page("The setup token is invalid or has expired.", status_code=403)
    response = _redirect(SETUP_COOKIE_PATH)
    _set_cookie(response, request, "anemo-setup", token, age=600, path=SETUP_COOKIE_PATH)
    return response


@router.get("/setup/admin")
async def admin_form(request: Request):
    if not await run_in_threadpool(accounts.bootstrap_required):
        return _redirect("/auth/login")
    token = request.cookies.get("anemo-setup", "")
    if not await run_in_threadpool(accounts.validate_setup_token, token):
        return _redirect("/auth/setup")
    return auth_pages.admin_page()


@router.post("/setup/admin")
async def create_admin(request: Request):
    if not await run_in_threadpool(accounts.bootstrap_required):
        return _redirect("/auth/login")
    token = request.cookies.get("anemo-setup", "")
    if not await run_in_threadpool(accounts.validate_setup_token, token):
        return _redirect("/auth/setup")
    values = await _form(request)
    try:
        session = await run_sync(accounts.create_admin, token, values.get("username", ""),
                                 values.get("password", ""), limiter=request.state.password_checks)
    except accounts.AuthProblem as error:
        return auth_pages.admin_page(str(error), status_code=error.status)
    response = _signed_in_response(request, session)
    _clear_cookie(response, request, "anemo-setup", path=SETUP_COOKIE_PATH)
    return response


@router.get("/login")
async def login_form(request: Request):
    if await run_in_threadpool(accounts.bootstrap_required):
        return _redirect("/auth/setup")
    return auth_pages.login_page(next_path=_next_path(request.query_params.get("next", "/")))


@router.post("/login")
async def login(request: Request):
    if await run_in_threadpool(accounts.bootstrap_required):
        return _redirect("/auth/setup")
    values = await _form(request)
    next_path = _next_path(values.get("next", "/"))
    session = await run_sync(accounts.login, values.get("username", ""), values.get("password", ""),
                             limiter=request.state.password_checks)
    if session is None:
        log.info("Studio login rejected")
        return auth_pages.login_page("The username or password is incorrect.", status_code=401, next_path=next_path)
    return _signed_in_response(request, session, location=next_path)


@router.get("/account")
async def account_redirect():
    return _redirect("/settings")


@settings_router.get("")
async def settings(request: Request):
    user = request.state.user
    return auth_pages.settings_page(user.username, can_manage_team=user.role == "admin")


@settings_router.get("/team")
async def team_settings(request: Request):
    if request.state.user.role != "admin":
        raise HTTPException(403, "Only the administrator can manage the team.")
    return auth_pages.team_settings_page(**await run_in_threadpool(team_repository.team_settings))


@settings_router.post("/team/{user_id}")
async def save_team_policy(request: Request, user_id: str):
    actor = request.state.user
    if actor.role != "admin":
        raise HTTPException(403, "Only the administrator can manage the team.")
    fields = await _form_fields(request, max_bytes=16_384, max_fields=70)
    limits = [value for field, value in fields if field == "daily_limit"]
    limits_valid = len(limits) == 1 and limits[0].isascii() and limits[0].isdecimal() and len(limits[0]) <= 5
    try:
        if not limits_valid:
            raise Problem(422, "Enter a whole number for the daily request limit.")
        enabled_models = set()
        for field, value in fields:
            if field == "model":
                provider, _, model = value.partition(":")
                enabled_models.add((provider, model))
        await run_in_threadpool(team_repository.save_policy, actor.id, user_id, int(limits[0]), enabled_models)
    except Problem as error:
        return auth_pages.team_settings_page(
            **await run_in_threadpool(team_repository.team_settings),
            error=str(error), status_code=error.status,
        )
    return _redirect("/settings/team")


@router.post("/invitations")
async def issue_invitation(request: Request):
    user = request.state.user
    try:
        token = await run_in_threadpool(accounts.issue_invitation, user.id)
    except accounts.AuthProblem as error:
        raise HTTPException(error.status, str(error)) from None
    return auth_pages.team_settings_page(
        **await run_in_threadpool(team_repository.team_settings),
        invite_url=f"{_origin(request)}{SIGNUP_PATH}#{token}", invite_token=token,
    )


@router.post("/logout")
async def logout(request: Request):
    name = _session_cookie(request)
    await run_in_threadpool(accounts.revoke_session, request.cookies[name])
    response = _redirect("/auth/login")
    _clear_cookie(response, request, name)
    return response


@signup_router.get(SIGNUP_PATH)
async def signup():
    if await run_in_threadpool(accounts.bootstrap_required):
        return _redirect("/auth/setup")
    return auth_pages.signup_page()


@signup_router.post(SIGNUP_PATH)
async def verify_invitation(request: Request):
    token = (await _form(request)).get("token", "").strip()
    if not await run_in_threadpool(accounts.validate_invitation, token):
        log.info("Studio invitation token rejected")
        return auth_pages.signup_page("This invitation is invalid, expired, or already used.", status_code=403)
    response = _redirect(SIGNUP_CREDENTIALS_PATH)
    _set_cookie(response, request, SIGNUP_COOKIE, token, age=600, path=SIGNUP_CREDENTIALS_PATH)
    return response


@signup_router.get(SIGNUP_CREDENTIALS_PATH)
async def signup_credentials(request: Request):
    token = request.cookies.get(SIGNUP_COOKIE, "")
    if not await run_in_threadpool(accounts.validate_invitation, token):
        return _redirect(SIGNUP_PATH)
    return auth_pages.signup_credentials_page()


@signup_router.post(SIGNUP_CREDENTIALS_PATH)
async def create_member(request: Request):
    token = request.cookies.get(SIGNUP_COOKIE, "")
    values = await _form(request)
    try:
        session = await run_sync(accounts.redeem_invitation, token, values.get("username", ""),
                                 values.get("password", ""), limiter=request.state.password_checks)
    except accounts.AuthProblem as error:
        if error.status != 403:
            return auth_pages.signup_credentials_page(str(error), status_code=error.status)
        return _redirect(SIGNUP_PATH)
    response = _signed_in_response(request, session)
    _clear_cookie(response, request, SIGNUP_COOKIE, path=SIGNUP_CREDENTIALS_PATH)
    return response


async def retire_service_worker() -> Response:
    return Response(RETIRED_SERVICE_WORKER, media_type="application/javascript")
