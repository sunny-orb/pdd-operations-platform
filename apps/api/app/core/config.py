"""集中读取公开配置与私密环境变量。"""

import os
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEEPSEEK_MODEL = "bailian:deepseek-v4.1-flash-1017"
DIRECT_DEEPSEEK_MODEL = "deepseek:deepseek-flash"
API_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class LarkCliSettings(BaseSettings):
    """独立 SOP 子进程只需解析服务端的 CLI 命令配置。"""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True
    )
    lark_cli_bin: str = "lark-cli"


def lark_cli_executable() -> str:
    """服务环境覆盖 API 配置文件；从仓库根目录启动的后台任务也读取同一项配置。"""
    return (
        os.environ.get("LARK_CLI_BIN")
        or LarkCliSettings(_env_file=API_ENV_FILE, _env_ignore_empty=True).lark_cli_bin
    )


class Settings(LarkCliSettings):
    """应用设置；环境变量为输入，字段校验后的设置供服务使用。"""

    app_env: Literal["development", "test", "production"] = "development"
    auth_mode: Literal["gateway", "feishu"] = "gateway"
    auth_origin: str = ""
    feishu_app_id: str = ""
    feishu_app_secret: SecretStr = SecretStr("")
    feishu_tenant_key: str = ""
    feishu_allowed_open_ids: list[str] = Field(default_factory=list)
    auth_session_seconds: int = Field(default=259200, ge=300, le=259200)
    assistant_production_enabled: bool = False
    assistant_max_concurrent: int = Field(default=1, ge=1, le=2)
    assistant_requests_per_minute: int = Field(default=20, ge=1, le=60)
    assistant_model: str = DEEPSEEK_MODEL
    assistant_business_data_enabled: bool = False
    assistant_business_providers: list[str] = Field(default_factory=list)
    deepseek_api_key: SecretStr = SecretStr("")
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_thinking_enabled: bool = True
    bailian_api_key: SecretStr = SecretStr("")
    bailian_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    database_url: SecretStr = SecretStr("")
    cors_origins: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]
    db_pool_size: int = Field(default=8, ge=1, le=20)
    db_max_overflow: int = Field(default=4, ge=0, le=10)
    db_connect_timeout_seconds: int = Field(default=5, ge=1, le=30)
    content_reuse_enabled: bool = False

    @model_validator(mode="after")
    def validate_auth(self):
        """飞书模式缺配置即拒启；生产只接受固定 HTTPS 同源地址，不回显秘密。"""
        if self.auth_mode != "feishu":
            return self
        if not all(
            (
                self.feishu_app_id.strip(),
                self.feishu_app_secret.get_secret_value(),
                self.feishu_tenant_key.strip(),
                self.database_url.get_secret_value(),
            )
        ):
            raise ValueError("飞书认证缺少应用、企业或数据库配置")
        origin = urlsplit(self.auth_origin)
        local = self.app_env != "production" and origin.hostname in ("127.0.0.1", "localhost")
        if (
            origin.scheme not in ("http", "https")
            or not origin.hostname
            or (origin.scheme != "https" and not local)
            or origin.username
            or origin.password
            or origin.path
            or origin.query
            or origin.fragment
            or self.auth_origin.endswith(":")
            or any(c.isspace() or ord(c) < 32 for c in self.auth_origin)
        ):
            raise ValueError("AUTH_ORIGIN 须为固定 HTTPS origin；仅本机开发允许 HTTP")
        try:
            _ = origin.port
        except ValueError:
            raise ValueError("AUTH_ORIGIN 端口无效") from None
        return self

    @property
    def assistant_models(self) -> list[str]:
        """只启用指定的单个 DeepSeek；留空或其他型号会关闭问答。"""
        supported = {DEEPSEEK_MODEL, DIRECT_DEEPSEEK_MODEL}
        return [self.assistant_model] if self.assistant_model in supported else []

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        """检查数据库类型；输入为私密 URL，输出原值，不在错误中输出凭据。"""
        url = value.get_secret_value()
        if url and not url.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL 必须使用 postgresql+psycopg 协议")
        return value
