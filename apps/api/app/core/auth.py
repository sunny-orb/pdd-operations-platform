"""所有业务 API 的统一身份边界，健康接口与四个登录入口分别处理。"""

import hmac
import logging

from app.modules.authentication.repository import read_session
from app.modules.authentication.service import (
    AuthError,
    allowed_identity,
    csrf_token,
    valid_token,
)

PUBLIC_AUTH_PATHS = frozenset(
    {
        "/api/v1/auth/session",
        "/api/v1/auth/feishu/start",
        "/api/v1/auth/feishu/callback",
    }
)


def cookie_name(settings, purpose="session"):
    return ("__Host-" if settings.auth_origin.startswith("https://") else "") + "pdd_" + purpose


def session_identity(request, settings):
    """Cookie 只作随机索引；每次由数据库、应用、企业和当前白名单确认身份。"""
    token = request.cookies.get(cookie_name(settings))
    if not valid_token(token):
        return None
    identity = read_session(request.app.state.engine, token)
    if not identity or identity["app_id"] != settings.feishu_app_id:
        return None
    return identity if allowed_identity(settings, identity) else None


def authorize_request(request, settings):
    """输入请求，设置可信身份或拒绝；写操作同时核验固定 Origin 与 CSRF。"""
    path = request.url.path
    if settings.auth_mode != "feishu" or not (path == "/api/v1" or path.startswith("/api/v1/")):
        return
    if path in PUBLIC_AUTH_PATHS:
        return
    identity = session_identity(request, settings)
    if identity is None:
        raise AuthError("AUTH_REQUIRED")
    request.state.identity = identity
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        provided = request.headers.get("X-CSRF-Token", "")
        expected = csrf_token(request.cookies[cookie_name(settings)])
        if request.headers.get("Origin") != settings.auth_origin or not hmac.compare_digest(
            provided, expected
        ):
            raise AuthError("CSRF_REJECTED", 403)


class AuthAccessLogFilter(logging.Filter):
    """认证回调日志只保留路径，不记录授权码、state或上游错误参数。"""

    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            address, method, target, version, status = record.args
            if isinstance(target, str) and target.startswith("/api/v1/auth/"):
                record.args = address, method, target.split("?", 1)[0], version, status
        return True


def protect_auth_access_logs():
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(item, AuthAccessLogFilter) for item in logger.filters):
        logger.addFilter(AuthAccessLogFilter())
