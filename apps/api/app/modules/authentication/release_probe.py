"""容器内发布验收的短期会话；走正常认证，无公开入口或员工权限特判。"""

import secrets
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from .repository import create_session, revoke_session


@contextmanager
def release_session(engine, settings):
    """输入受信部署配置，提供只留内存的Cookie；退出时撤销，异常终止五分钟失效。"""
    if settings.auth_mode != "feishu" or settings.feishu_allowed_open_ids:
        raise ValueError("RELEASE_PROBE_IDENTITY_NOT_ALLOWED")
    token = secrets.token_urlsafe(32)
    identity = {
        "tenant_key": settings.feishu_tenant_key,
        "open_id": "deployment-release-check",
        "name": "发布验收",
    }
    config = settings.model_copy(update={"auth_session_seconds": 300})
    try:
        create_session(
            engine,
            config,
            token,
            identity,
            datetime.now(UTC) + timedelta(minutes=5),
            None,
        )
        prefix = "__Host-" if settings.auth_origin.startswith("https://") else ""
        yield prefix + "pdd_session=" + token
    finally:
        revoke_session(engine, token)
