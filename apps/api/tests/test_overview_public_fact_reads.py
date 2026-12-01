"""真实 PostgreSQL 核对宽结果的有界读取、跨批顺序及精确金额。"""

import pytest
import sqlalchemy as sa

from app.core.database_diagnostics import classify_database_failure
from app.db import connection as db
from app.modules.product_board.repository import snapshot
from app.modules.product_board.source import normalize
from app.modules.product_board.storage import ProductBoardStore
from tests.test_product_board_storage import candidate

pytest_plugins = ["tests.sales_pg_support"]


def test_default_product_overview_fetches_groups_in_batches_and_keeps_every_row(sales_pg, tmp_path):
    end, inputs = candidate()
    inputs["product_daily"] = normalize(
        "product_daily",
        [
            dict(
                z_id=i,
                shop_id="663599807",
                spu_id=str(1000 + i),
                dt=end.isoformat(),
                time_granularity="day",
                product_uv=i,
                transaction_amount=f"{i}.0099",
            )
            for i in range(1, 76)
        ],
        end,
    )
    ProductBoardStore(sales_pg, tmp_path).run(lambda hb: (end, inputs))
    fetches = []

    def observe(conn, cursor, sql, params, context, many):
        if "array_agg(product_revenue ORDER BY position)" in sql:
            fetches.append(
                (getattr(cursor, "name", None), context.execution_options.get("yield_per"))
            )

    sa.event.listen(sales_pg, "after_cursor_execute", observe)
    try:
        with snapshot(sales_pg) as repo:
            expected = repo.rows(end, end, include_identity=False)
            assert len(expected) == 75
            assert repo.overview_rows(end, end) == expected
    finally:
        sa.event.remove(sales_pg, "after_cursor_execute", observe)
    assert len(fetches) == 1
    name, size = fetches[0]
    assert name and size == 32


def test_slow_fact_stream_expires_and_closes_its_cursor(sales_pg, monkeypatch):
    """超出累计预算时归还游标，原连接还能查询；报告给前端的仍为读取超时。"""
    # 前一批已经返回，消费期间用尽预算，不需要让测试真实等待一分钟。
    clock = iter((0.0, 1.0, 62.0))
    monkeypatch.setattr(db, "monotonic", lambda: next(clock))
    with sales_pg.begin() as conn:
        rows = db.fact_mappings(conn, sa.text("SELECT generate_series(1,96) AS n"), {})
        assert [next(rows)["n"] for _ in range(32)] == list(range(1, 33))
        with pytest.raises(sa.exc.SQLAlchemyError) as failure:
            next(rows)
        assert classify_database_failure(failure.value).code == "QUERY_TIMEOUT"
        assert conn.scalar(sa.text("SELECT count(*) FROM pg_cursors")) == 0
