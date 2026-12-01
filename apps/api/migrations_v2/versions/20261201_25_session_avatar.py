"""会话追加可空飞书头像快照，已有会话及经营数据保持。"""

from alembic import op

revision = "20261201_25"
down_revision = "20261201_24"
branch_labels = depends_on = None


def upgrade():
    op.execute("""ALTER TABLE public.auth_sessions ADD COLUMN avatar_url TEXT;
    COMMENT ON COLUMN public.auth_sessions.avatar_url
      IS '登录当时飞书头像HTTPS地址，可空，不用作认证凭据';""")


def downgrade():
    op.execute("ALTER TABLE public.auth_sessions DROP COLUMN avatar_url")
