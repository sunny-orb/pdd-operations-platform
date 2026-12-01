"""新增可撤销平台会话及一次性飞书登录尝试，不修改经营对象。"""

from alembic import op

revision = "20261201_24"
down_revision = "20261128_23"
branch_labels = depends_on = None


def upgrade():
    op.execute("""CREATE TABLE public.auth_login_attempts (
      state_hash TEXT PRIMARY KEY CHECK (state_hash ~ '^[0-9a-f]{64}$'),
      browser_hash TEXT NOT NULL CHECK (browser_hash ~ '^[0-9a-f]{64}$'),
      code_verifier TEXT NOT NULL CHECK (code_verifier ~ '^[A-Za-z0-9._~-]{43,128}$'),
      return_to TEXT NOT NULL CHECK (length(return_to) BETWEEN 1 AND 2048),
      created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
      expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > created_at)
    );
    CREATE INDEX ix_auth_login_attempts_expiry ON public.auth_login_attempts(expires_at);
    CREATE TABLE public.auth_sessions (
      token_hash TEXT PRIMARY KEY CHECK (token_hash ~ '^[0-9a-f]{64}$'),
      app_id TEXT NOT NULL CHECK (btrim(app_id) <> ''),
      tenant_key TEXT NOT NULL CHECK (btrim(tenant_key) <> ''),
      open_id TEXT NOT NULL CHECK (btrim(open_id) <> ''),
      display_name TEXT NOT NULL CHECK (btrim(display_name) <> ''),
      created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
      expires_at TIMESTAMPTZ NOT NULL CHECK (expires_at > created_at)
    );
    CREATE INDEX ix_auth_sessions_expiry ON public.auth_sessions(expires_at);
    REVOKE ALL ON public.auth_login_attempts,public.auth_sessions FROM PUBLIC,pdd_ingest;
    GRANT SELECT,INSERT,DELETE ON public.auth_login_attempts,public.auth_sessions TO pdd_app;
    COMMENT ON TABLE public.auth_login_attempts
      IS '五分钟内一次性飞书授权尝试，浏览器绑定后原子消费';
    COMMENT ON COLUMN public.auth_login_attempts.state_hash IS '随机授权状态SHA-256，不存明文';
    COMMENT ON COLUMN public.auth_login_attempts.browser_hash IS 'HttpOnly浏览器绑定随机值SHA-256';
    COMMENT ON COLUMN public.auth_login_attempts.code_verifier
      IS '仅本次授权使用的S256 PKCE verifier';
    COMMENT ON COLUMN public.auth_login_attempts.return_to IS '校验后的站内返回路径及筛选参数';
    COMMENT ON COLUMN public.auth_login_attempts.created_at IS '授权尝试创建时刻';
    COMMENT ON COLUMN public.auth_login_attempts.expires_at IS '授权尝试失效时刻';
    COMMENT ON TABLE public.auth_sessions IS '平台可撤销浏览器会话，不保存飞书访问令牌';
    COMMENT ON COLUMN public.auth_sessions.token_hash IS '256位随机会话令牌SHA-256，不存明文';
    COMMENT ON COLUMN public.auth_sessions.app_id IS '颁发会话的飞书应用ID';
    COMMENT ON COLUMN public.auth_sessions.tenant_key IS '飞书验证返回的企业身份';
    COMMENT ON COLUMN public.auth_sessions.open_id IS '该应用内用户身份，与企业及应用共同校验';
    COMMENT ON COLUMN public.auth_sessions.display_name
      IS '登录当时飞书姓名展示快照，不用作认证凭据';
    COMMENT ON COLUMN public.auth_sessions.created_at IS '会话创建时刻';
    COMMENT ON COLUMN public.auth_sessions.expires_at IS '固定失效时刻，不滑动续期';
    """)


def downgrade():
    op.execute("DROP TABLE public.auth_login_attempts,public.auth_sessions")
