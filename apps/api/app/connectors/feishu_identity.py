"""仅在登录时兑换授权码和核对身份，不访问用户业务资源或保存飞书令牌。"""

import logging
from datetime import UTC, datetime, timedelta

import httpx2 as httpx

from app.modules.authentication.service import AuthError, safe_avatar_url

logger = logging.getLogger(__name__)


def http_client():
    return httpx.Client(timeout=10, follow_redirects=False, trust_env=False)


def exchange_identity(settings, code, verifier):
    """输入一次性 code/PKCE，输出最小身份与实际截止；外部错误统一脱敏。"""
    started = datetime.now(UTC)
    stage = "token"
    response = None
    provider_code = None
    try:
        with http_client() as client:
            response = client.post(
                # 授权码文档明确：此授权入口的PKCE目前须搭配v2令牌端点。
                "https://open.feishu.cn/open-apis/authen/v2/oauth/token",
                json={
                    "grant_type": "authorization_code",
                    "client_id": settings.feishu_app_id,
                    "client_secret": settings.feishu_app_secret.get_secret_value(),
                    "code": code,
                    "redirect_uri": settings.auth_origin + "/api/v1/auth/feishu/callback",
                    "code_verifier": verifier,
                },
            )
            token = response.json()
            provider_code = token.get("code")
            response.raise_for_status()
            if (
                token.get("code") != 0
                or not isinstance(token.get("access_token"), str)
                or not token["access_token"]
                or type(token.get("expires_in")) is not int
                or token["expires_in"] <= 0
                or token.get("token_type", "").lower() != "bearer"
            ):
                raise ValueError("invalid token")
            stage = "identity"
            response = client.get(
                "https://open.feishu.cn/open-apis/authen/v1/user_info",
                headers={"Authorization": "Bearer " + token["access_token"]},
            )
            body = response.json()
            provider_code = body.get("code")
            response.raise_for_status()
            data = body.get("data", {})
            if body.get("code") != 0 or not all(
                isinstance(data.get(key), str) and data[key].strip()
                for key in ("tenant_key", "open_id", "name")
            ):
                raise ValueError("invalid identity")
            return (
                {
                    **{key: data[key] for key in ("tenant_key", "open_id", "name")},
                    "avatar_url": safe_avatar_url(data.get("avatar_thumb"))
                    or safe_avatar_url(data.get("avatar_url")),
                },
                started + timedelta(seconds=settings.auth_session_seconds),
            )
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, KeyError, OverflowError) as exc:
        logger.warning(
            "飞书登录失败 stage=%s status=%s provider_code=%s type=%s",
            stage,
            response.status_code if response is not None else "unavailable",
            provider_code if type(provider_code) is int else "absent",
            type(exc).__name__,
        )
        raise AuthError("provider_unavailable", 503) from None
