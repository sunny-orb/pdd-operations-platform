"""惰性建立 PostgreSQL 连接，不在应用启动时创建业务表。"""

from time import monotonic

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings

# 实测公网宽结果每次最多回传 32 行；只在显式迭代的经营事实查询使用服务端游标。
FACT_READ_BATCH_ROWS = 32
FACT_READ_SECONDS = 60


class FactReadDeadlineExceeded(SQLAlchemyError):
    """宽结果本次分批读取已用完预算。"""


def fact_mappings(connection, statement, parameters):
    """在调用方同一事务内分批读完宽结果，到期或异常会关闭游标；保留原行序和列类型。"""
    deadline = monotonic() + FACT_READ_SECONDS
    with connection.execute(
        statement, parameters, execution_options={"yield_per": FACT_READ_BATCH_ROWS}
    ) as result:
        for batch in result.mappings().partitions(FACT_READ_BATCH_ROWS):
            if monotonic() >= deadline:
                raise FactReadDeadlineExceeded()
            yield from batch


def build_engine(settings: Settings) -> Engine | None:
    """按配置建立连接池；输入设置，返回引擎，未配置时返回 None。"""
    url = settings.database_url.get_secret_value()
    if not url:
        return None
    return create_engine(
        url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        pool_timeout=settings.db_connect_timeout_seconds,
        hide_parameters=True,
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            "options": "-c statement_timeout=5000",
        },
    )


def database_available(engine: Engine | None) -> bool:
    """检查连接可用性；输入引擎，返回布尔值，业务迁移和数据质量另行检查。"""
    if engine is None:
        return False
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return True
