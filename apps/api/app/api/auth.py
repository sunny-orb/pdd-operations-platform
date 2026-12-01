"""登录协议：飞书重定向、最小会话响应及本平台退出。"""

import base64
import hashlib
import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.connectors.feishu_identity import exchange_identity
from app.core.auth import cookie_name, session_identity
from app.modules.authentication.repository import (
    consume_attempt,
    create_session,
    revoke_session,
    start_attempt,
)
from app.modules.authentication.service import (
    AuthError,
    allowed_identity,
    csrf_token,
    safe_return_to,
    valid_token,
)

router = APIRouter(prefix="/api/v1/auth", tags=["登录"])


def auth_settings(request):
    settings = request.app.state.auth_settings
    if settings.auth_mode != "feishu":
        raise AuthError("AUTH_NOT_ENABLED", 404)
    return settings


def set_cookie(response, settings, value, purpose, age):
    response.set_cookie(
        cookie_name(settings, purpose),
        value,
        max_age=age,
        path="/",
        httponly=True,
        secure=settings.auth_origin.startswith("https://"),
        samesite="lax",
    )


def clear_cookie(response, settings, purpose):
    response.delete_cookie(
        cookie_name(settings, purpose),
        path="/",
        httponly=True,
        secure=settings.auth_origin.startswith("https://"),
        samesite="lax",
    )


@router.get("/session")
def session(request: Request):
    settings = request.app.state.auth_settings
    enabled = settings.auth_mode == "feishu"
    identity = session_identity(request, settings) if enabled else None
    data = {
        "enabled": enabled,
        "authenticated": identity is not None,
        "user": {"name": identity["display_name"], "avatar_url": identity["avatar_url"]}
        if identity else None,
        "csrf_token": csrf_token(request.cookies[cookie_name(settings)]) if identity else None,
    }
    response = JSONResponse({"data": data}, headers={"Cache-Control": "no-store"})
    return response


@router.get("/feishu/start")
def start(request: Request, return_to: str = "/"):
    settings = auth_settings(request)
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    previous = request.cookies.get(cookie_name(settings, "browser"))
    browser = previous if valid_token(previous) else secrets.token_urlsafe(32)
    start_attempt(request.app.state.engine, state, browser, verifier, safe_return_to(return_to))
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    response = RedirectResponse(
        "https://accounts.feishu.cn/open-apis/authen/v1/authorize?"
        + urlencode(
            {
                "client_id": settings.feishu_app_id,
                "response_type": "code",
                "state": state,
                "redirect_uri": settings.auth_origin + "/api/v1/auth/feishu/callback",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        ),
        status_code=303,
    )
    set_cookie(response, settings, browser, "browser", 300)
    return response


@router.get("/feishu/callback")
def callback(request: Request, state: str = "", code: str = "", error: str = ""):
    settings = auth_settings(request)
    browser = request.cookies.get(cookie_name(settings, "browser"))
    attempt = (
        consume_attempt(request.app.state.engine, state, browser)
        if valid_token(state) and valid_token(browser)
        else None
    )
    reason, token = "invalid_state", None
    target = "/"
    if attempt:
        target = attempt["return_to"]
        if error == "access_denied":
            reason = "access_denied"
        elif code and len(code) <= 4096 and not error:
            try:
                identity, expires = exchange_identity(settings, code, attempt["code_verifier"])
                if not allowed_identity(settings, identity):
                    raise AuthError("forbidden", 403)
                token = secrets.token_urlsafe(32)
                create_session(
                    request.app.state.engine,
                    settings,
                    token,
                    identity,
                    expires,
                    request.cookies.get(cookie_name(settings)),
                )
            except AuthError as exc:
                reason = exc.code
    response = RedirectResponse(
        target if token else "/login?" + urlencode({"reason": reason}), status_code=303
    )
    clear_cookie(response, settings, "browser")
    if token:
        set_cookie(response, settings, token, "session", settings.auth_session_seconds)
    return response


@router.post("/logout", status_code=204)
def logout(request: Request):
    settings = auth_settings(request)
    revoke_session(request.app.state.engine, request.cookies[cookie_name(settings)])
    response = Response(status_code=204)
    clear_cookie(response, settings, "session")
    clear_cookie(response, settings, "browser")
    return response
