"""真实 PostgreSQL 登录状态；每次消费/退出独立提交，不依赖 worker 内存。"""

from sqlalchemy import text

from .service import AuthError, digest


def start_attempt(engine, state, browser, verifier, return_to):
    """清理可再生过期状态；限定活跃尝试总量，单浏览器仅保留最新尝试。"""
    with engine.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(726411,20261201)"))
        c.execute(
            text(
                """DELETE FROM public.auth_login_attempts
                WHERE expires_at<=clock_timestamp() OR browser_hash=:browser"""
            ),
            {"browser": digest(browser)},
        )
        c.execute(text("DELETE FROM public.auth_sessions WHERE expires_at<=clock_timestamp()"))
        if c.scalar(text("SELECT count(*) FROM public.auth_login_attempts")) >= 1000:
            raise AuthError("AUTH_BUSY", 429)
        c.execute(
            text("""INSERT INTO public.auth_login_attempts
          (state_hash,browser_hash,code_verifier,return_to,expires_at)
          VALUES (:state,:browser,:verifier,:target,clock_timestamp()+interval '5 minutes')"""),
            {
                "state": digest(state),
                "browser": digest(browser),
                "verifier": verifier,
                "target": return_to,
            },
        )


def consume_attempt(engine, state, browser):
    """在同一 DELETE 匹配状态、浏览器及有效期；提交后才允许兑换上游令牌。"""
    with engine.begin() as c:
        return (
            c.execute(
                text("""DELETE FROM public.auth_login_attempts
          WHERE state_hash=:state AND browser_hash=:browser AND expires_at>clock_timestamp()
          RETURNING code_verifier,return_to"""),
                {"state": digest(state), "browser": digest(browser)},
            )
            .mappings()
            .one_or_none()
        )


def create_session(engine, settings, token, identity, expires_at, old_token):
    with engine.begin() as c:
        if old_token:
            c.execute(
                text("DELETE FROM public.auth_sessions WHERE token_hash=:token"),
                {"token": digest(old_token)},
            )
        c.execute(
            text("""INSERT INTO public.auth_sessions
          (token_hash,app_id,tenant_key,open_id,display_name,avatar_url,expires_at)
          VALUES (:token,:app,:tenant,:user,:name,:avatar,
            LEAST(:expires,clock_timestamp()+make_interval(secs=>:ttl)))"""),
            {
                "token": digest(token),
                "app": settings.feishu_app_id,
                "tenant": identity["tenant_key"],
                "user": identity["open_id"],
                "name": identity["name"],
                "avatar": identity.get("avatar_url"),
                "expires": expires_at,
                "ttl": settings.auth_session_seconds,
            },
        )


def read_session(engine, token):
    with engine.connect() as c:
        return (
            c.execute(
                text("""SELECT app_id,tenant_key,open_id,display_name,avatar_url
          FROM public.auth_sessions
          WHERE token_hash=:token AND expires_at>clock_timestamp()"""),
                {"token": digest(token)},
            )
            .mappings()
            .one_or_none()
        )


def revoke_session(engine, token):
    with engine.begin() as c:
        c.execute(
            text("DELETE FROM public.auth_sessions WHERE token_hash=:token"),
            {"token": digest(token)},
        )
