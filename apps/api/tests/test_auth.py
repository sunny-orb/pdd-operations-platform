"""登录安全边界：真实 PostgreSQL 会话，仅飞书 HTTP 使用传输层替身。"""

import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from app.core.config import Settings
from app.main import create_app

pytest_plugins = ["tests.sales_pg_support"]


@pytest.mark.parametrize("fail", [False, True])
def test_release_probe_session_uses_normal_auth_and_cleans_only_its_session(sales_pg, fail):
    from app.modules.authentication.release_probe import release_session
    from app.modules.authentication.repository import create_session, read_session

    config = settings()
    employee = secrets.token_urlsafe(32)
    create_session(
        sales_pg,
        config,
        employee,
        {"tenant_key": "company", "open_id": "ou_employee", "name": "运营"},
        datetime.now(UTC) + timedelta(days=3),
        None,
    )
    token = None
    try:
        with release_session(sales_pg, config) as cookie:
            token = cookie.split("=", 1)[1]
            identity = read_session(sales_pg, token)
            assert identity["display_name"] == "发布验收"
            assert identity["open_id"] == "deployment-release-check"
            with sales_pg.connect() as connection:
                remaining = connection.scalar(
                    text(
                        "SELECT extract(epoch FROM expires_at-clock_timestamp()) "
                        "FROM auth_sessions WHERE display_name='发布验收'"
                    )
                )
                assert 0 < remaining <= 300
                assert (
                    connection.scalar(
                        text("SELECT count(*) FROM auth_sessions WHERE token_hash=:token"),
                        {"token": token},
                    )
                    == 0
                )
            with patch("app.main.build_engine", return_value=sales_pg):
                with TestClient(create_app(config), base_url=config.auth_origin) as client:
                    assert client.get("/api/v1/auth/session", headers={"Cookie": cookie}).json()[
                        "data"
                    ]["authenticated"]
                    assert (
                        client.get(
                            "/api/v1/release-unknown-route", headers={"Cookie": cookie}
                        ).status_code
                        == 404
                    )
            if fail:
                raise RuntimeError("probe failed")
    except RuntimeError:
        assert fail
    assert token and read_session(sales_pg, token) is None
    assert read_session(sales_pg, employee)["open_id"] == "ou_employee"


def test_release_probe_never_expands_an_employee_allowlist(sales_pg):
    from app.modules.authentication.release_probe import release_session

    with pytest.raises(ValueError, match="RELEASE_PROBE_IDENTITY_NOT_ALLOWED"):
        with release_session(sales_pg, settings(feishu_allowed_open_ids=["ou_employee"])):
            pytest.fail("must not enter")


def settings(**overrides):
    return Settings(
        _env_file=None,
        **{
            "app_env": "test",
            "database_url": "postgresql+psycopg://unused@127.0.0.1/test",
            "auth_mode": "feishu",
            "auth_origin": "http://127.0.0.1:5173",
            "feishu_app_id": "cli_test",
            "feishu_app_secret": "private-app-secret",
            "feishu_tenant_key": "company",
            **overrides,
        },
    )


def test_gateway_session_endpoint_explicitly_reports_existing_mode():
    with TestClient(create_app(Settings(_env_file=None))) as client:
        response = client.get("/api/v1/auth/session")
        assert response.status_code == 200
        assert response.json()["data"] == {
            "enabled": False,
            "authenticated": False,
            "user": None,
            "csrf_token": None,
        }
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "changes",
    [
        {"feishu_app_secret": ""},
        {"feishu_tenant_key": ""},
        {"auth_origin": "https://a/b"},
        {"auth_origin": "http://example.com"},
        {"app_env": "production"},
        {"database_url": ""},
        {"auth_origin": "https://user:password@example.com"},
    ],
)
def test_incomplete_or_unsafe_auth_configuration_refuses_startup(changes):
    with pytest.raises(ValidationError):
        settings(**changes)


@pytest.fixture
def authenticated_app(sales_pg):
    with patch("app.main.build_engine", return_value=sales_pg):
        with TestClient(create_app(settings()), base_url="http://127.0.0.1:5173") as client:
            yield client, sales_pg


def begin(client, return_to="/products?keyword=测试"):
    response = client.get(
        "/api/v1/auth/feishu/start", params={"return_to": return_to}, follow_redirects=False
    )
    assert response.status_code == 303
    parameters = parse_qs(urlsplit(response.headers["location"]).query)
    assert urlsplit(response.headers["location"]).netloc == "accounts.feishu.cn"
    assert parameters["code_challenge_method"] == ["S256"]
    assert parameters["redirect_uri"] == ["http://127.0.0.1:5173/api/v1/auth/feishu/callback"]
    assert "scope" not in parameters  # 基本用户信息接口无需额外权限。
    return parameters["state"][0]


def provider(
    tenant="company", open_id="ou_operator", fail=False, avatar="https://example.test/avatar.png"
):
    def handle(request):
        if request.url == "https://open.feishu.cn/open-apis/authen/v2/oauth/token":
            body = {k: [v] for k, v in json.loads(request.content).items()}
            assert body["client_id"] == ["cli_test"]
            assert len(body["code_verifier"][0]) >= 43
            if fail:
                return httpx.Response(400, json={"code": 20004, "msg": "private upstream detail"})
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "access_token": "private-user-token",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": "",
                },
            )
        assert str(request.url) == "https://open.feishu.cn/open-apis/authen/v1/user_info"
        assert request.headers["Authorization"] == "Bearer private-user-token"
        return httpx.Response(
            200,
            json={
                "code": 0,
                "data": {
                    "open_id": open_id,
                    "tenant_key": tenant,
                    "name": "测试运营",
                    "avatar_thumb": avatar,
                },
            },
        )

    return httpx.Client(transport=httpx.MockTransport(handle))


def finish(client, state, **options):
    with patch("app.connectors.feishu_identity.http_client", return_value=provider(**options)):
        return client.get(
            "/api/v1/auth/feishu/callback",
            params={"state": state, "code": "valid-code"},
            follow_redirects=False,
        )


def test_business_apis_and_unknown_api_paths_are_closed_without_session(authenticated_app):
    client, _ = authenticated_app
    for path in [
        "/api/v1/products/meta",
        "/api/v1/assistant/models",
        "/api/v1/system/status",
        "/api/v1/published-versions",
        "/api/v1/unknown",
        "/api/v1/auth/unknown",
    ]:
        response = client.get(path, headers={"X-User-ID": "admin"})
        assert response.status_code == 401, path
        assert response.json()["error"]["code"] == "AUTH_REQUIRED"
        assert response.headers["cache-control"] == "no-store"
    assert client.get("/health/live").status_code == 200


def test_login_returns_to_original_page_and_logout_revokes_copied_cookie(authenticated_app):
    client, engine = authenticated_app
    state = begin(client)
    response = finish(client, state)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/products?keyword=")
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Domain=" not in cookie
    assert "private" not in cookie
    session = client.get("/api/v1/auth/session").json()["data"]
    assert session["authenticated"] and session["user"] == {
        "name": "测试运营",
        "avatar_url": "https://example.test/avatar.png",
    }
    assert "private" not in str(session)
    assert client.get("/api/v1/system/status").status_code == 200
    copied = dict(client.cookies)
    assert (
        client.post("/api/v1/auth/logout", headers={"Origin": "http://evil.test"}).status_code
        == 403
    )
    assert (
        client.post("/api/v1/auth/logout", headers={"Origin": "http://127.0.0.1:5173"}).status_code
        == 403
    )
    assert client.post("/api/v1/assistant/stop", json={"generation": "test"}).status_code == 403
    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Origin": "http://127.0.0.1:5173",
            "X-CSRF-Token": session["csrf_token"],
        },
    )
    assert response.status_code == 204
    client.cookies.update(copied)
    assert client.get("/api/v1/system/status").status_code == 401
    with engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM auth_sessions")) == 0


@pytest.mark.parametrize(
    "avatar",
    [None, "javascript:alert(1)", "http://example.test/a", "https://user:pass@example.test/a"],
)
def test_invalid_avatar_does_not_block_login_or_reach_browser(authenticated_app, avatar):
    client, _ = authenticated_app
    finish(client, begin(client), avatar=avatar)
    user = client.get("/api/v1/auth/session").json()["data"]["user"]
    assert user == {"name": "测试运营", "avatar_url": None}


def test_avatar_migration_preserves_existing_session(sales_pg):
    from migrations_v2.local import migrate
    from tests.sales_pg_support import downgrade_to

    with sales_pg.begin() as c:
        downgrade_to(c, "20261201_24")
        c.execute(
            text("""INSERT INTO auth_sessions
            (token_hash, app_id, tenant_key, open_id, display_name, expires_at)
            VALUES (:token, 'app', 'tenant', 'user', '既有用户', now()+interval '3 days')"""),
            {"token": "a" * 64},
        )
        migrate(c)
        row = c.execute(text("SELECT display_name,avatar_url FROM auth_sessions")).one()
        assert row == ("既有用户", None)
        downgrade_to(c, "20261201_24")
        assert c.scalar(text("SELECT display_name FROM auth_sessions")) == "既有用户"
        migrate(c)


def test_wrong_browser_and_replayed_state_cannot_create_session(authenticated_app):
    client, _ = authenticated_app
    state = begin(client)
    browser = dict(client.cookies)
    client.cookies.clear()
    response = finish(client, state)
    assert response.headers["location"] == "/login?reason=invalid_state"
    client.cookies.update(browser)
    assert finish(client, state).headers["location"].startswith("/products")
    assert finish(client, state).headers["location"] == "/login?reason=invalid_state"


@pytest.mark.parametrize(
    "options,reason",
    [
        ({"tenant": "outside"}, "forbidden"),
        ({"fail": True}, "provider_unavailable"),
    ],
)
def test_untrusted_identity_or_exchange_failure_never_creates_session(
    authenticated_app, options, reason
):
    client, engine = authenticated_app
    state = begin(client)
    response = finish(client, state, **options)
    assert response.headers["location"] == f"/login?reason={reason}"
    assert "private" not in response.text
    with engine.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM auth_sessions")) == 0


def test_expired_attempt_session_and_cancelled_consent(authenticated_app):
    client, engine = authenticated_app
    state = begin(client)
    with engine.begin() as c:
        c.execute(
            text(
                """UPDATE auth_login_attempts SET created_at=now()-interval '10 minutes',
                expires_at=now()-interval '1 minute'"""
            )
        )
    assert finish(client, state).headers["location"] == "/login?reason=invalid_state"
    state = begin(client)
    response = client.get(
        "/api/v1/auth/feishu/callback",
        params={"state": state, "error": "access_denied"},
        follow_redirects=False,
    )
    assert response.headers["location"] == "/login?reason=access_denied"
    state = begin(client)
    assert finish(client, state).status_code == 303
    with engine.begin() as c:
        c.execute(
            text(
                """UPDATE auth_sessions SET created_at=now()-interval '2 hours',
                expires_at=now()-interval '1 minute'"""
            )
        )
    assert client.get("/api/v1/system/status").status_code == 401


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.test",
        "//evil.test",
        "/\\evil.test",
        "/login",
        "/products%0d%0aLocation:evil",
        "/products\n",
    ],
)
def test_external_or_unsafe_return_targets_fall_back_to_center(authenticated_app, target):
    client, _ = authenticated_app
    state = begin(client, target)
    assert finish(client, state).headers["location"] == "/"


def test_database_keeps_only_session_hash_and_pdd_app_can_use_auth_tables(authenticated_app):
    client, engine = authenticated_app
    finish(client, begin(client))
    raw = client.cookies.get("pdd_session")
    with engine.begin() as c:
        c.exec_driver_sql("SET LOCAL ROLE pdd_app")
        stored = c.execute(
            text("SELECT token_hash, expires_at-created_at FROM auth_sessions")
        ).one()
        assert stored[0] == hashlib.sha256(raw.encode()).hexdigest()
        assert 259190 <= stored[1].total_seconds() <= 259200
        c.execute(text("DELETE FROM auth_sessions WHERE token_hash=:hash"), {"hash": stored[0]})


def test_concurrent_callbacks_consume_only_once(sales_pg):
    from app.modules.authentication.repository import consume_attempt, start_attempt

    state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    start_attempt(sales_pg, state, browser, secrets.token_urlsafe(32), "/sales")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: consume_attempt(sales_pg, state, browser), range(2)))
    assert sum(result is not None for result in results) == 1


def test_auth_migration_can_be_reversed_without_changing_business_tables(sales_pg):
    from migrations_v2.local import migrate
    from tests.sales_pg_support import downgrade_to

    with sales_pg.begin() as c:
        before = c.scalar(text("SELECT count(*) FROM current_datasets"))
        downgrade_to(c, "20261128_23")
        assert c.scalar(text("SELECT to_regclass('public.auth_sessions')")) is None
        migrate(c)
        assert c.scalar(text("SELECT count(*) FROM current_datasets")) == before
        assert c.scalar(text("SELECT count(*) FROM auth_sessions")) == 0
        assert not c.scalar(
            text("SELECT has_table_privilege('pdd_ingest','auth_sessions','SELECT')")
        )


def test_anonymous_session_check_never_deletes_a_concurrently_created_cookie(authenticated_app):
    client, _ = authenticated_app
    assert "set-cookie" not in client.get("/api/v1/auth/session").headers


def test_current_allowlist_is_checked_again_for_existing_sessions(authenticated_app):
    client, _ = authenticated_app
    assert finish(client, begin(client)).status_code == 303
    client.app.state.auth_settings.feishu_allowed_open_ids = ["another-user"]
    assert client.get("/api/v1/system/status").status_code == 401


def test_https_sessions_use_secure_host_only_cookies(sales_pg):
    with patch("app.main.build_engine", return_value=sales_pg):
        with TestClient(
            create_app(settings(auth_origin="https://dashboard.example")),
            base_url="https://dashboard.example",
        ) as client:
            response = client.get("/api/v1/auth/feishu/start", follow_redirects=False)
            assert "__Host-pdd_browser=" in response.headers["set-cookie"]
            assert "Secure" in response.headers["set-cookie"]
            state = parse_qs(urlsplit(response.headers["location"]).query)["state"][0]
            response = finish(client, state)
            assert "__Host-pdd_session=" in response.headers["set-cookie"]
            assert "Secure" in response.headers["set-cookie"]
