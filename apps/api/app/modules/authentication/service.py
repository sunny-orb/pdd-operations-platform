"""登录业务边界与不可预测凭据；不信任浏览器提交的身份。"""

import hashlib
import re
from urllib.parse import unquote, urlsplit


class AuthError(Exception):
    def __init__(self, code: str, status: int = 401):
        self.code, self.status = code, status
        super().__init__(code)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def valid_token(value: str | None) -> bool:
    return bool(value and re.fullmatch(r"[A-Za-z0-9_-]{43}", value))


def safe_return_to(value: str) -> str:
    """只保留既有看板入口及筛选，拒绝跨域、控制字符和转义绕过。"""
    if not value or len(value) > 2048:
        return "/"
    decoded = value
    for _ in range(3):
        if "\\" in decoded or any(ord(c) < 32 or ord(c) == 127 for c in decoded):
            return "/"
        decoded = unquote(decoded)
    parsed = urlsplit(decoded)
    if (
        parsed.scheme
        or parsed.netloc
        or parsed.fragment
        or not decoded.startswith("/")
        or parsed.path
        not in ("/", "/products", "/sales", "/store-sales", "/promotion", "/aftersales")
    ):
        return "/"
    return value


def csrf_token(session_token: str) -> str:
    return digest("pdd-csrf:" + session_token)


def safe_avatar_url(value) -> str | None:
    """只展示飞书返回的HTTPS头像；异常或缺失头像不影响身份认证。"""
    if not isinstance(value, str) or len(value) > 2048 or any(c.isspace() for c in value):
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme == "https" and parsed.hostname
            and not parsed.username and not parsed.password
        ):
            return value
    except ValueError:
        pass
    return None


def allowed_identity(settings, identity) -> bool:
    return identity["tenant_key"] == settings.feishu_tenant_key and (
        not settings.feishu_allowed_open_ids
        or identity["open_id"] in settings.feishu_allowed_open_ids
    )
