"""M1 发布前用实际逻辑视图核对投影多重集，仅回传有界摘要。"""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.modules.product_board import storage
from app.modules.product_board.source import normalize
from tests.test_product_board_storage import candidate

pytest_plugins = ["tests.sales_pg_support"]


@pytest.mark.parametrize("shared", [False, True])
def test_new_version_checks_read_view_once_and_returns_bounded_results(
    sales_pg,
    tmp_path,
    monkeypatch,
    shared,
):
    monkeypatch.setenv("CONTENT_REUSE_ENABLED", str(shared).lower())
    end, rows = candidate(duplicate_profile=False)
    rows["product_daily"] = normalize(
        "product_daily",
        [
            dict(
                z_id=i,
                shop_id="663599807",
                spu_id=str(i),
                dt=str(end),
                time_granularity="day",
                transaction_amount="123.4000",
                spu_name='原名\n\\与引号"',
            )
            for i in range(1, 702)
        ],
        end,
    )
    results = []

    def observe(conn, cursor, sql, params, context, many):
        if "FROM public.read_product_daily_facts" in sql:
            results.append(cursor.rowcount)

    sa.event.listen(sales_pg, "after_cursor_execute", observe)
    try:
        storage.ProductBoardStore(sales_pg, tmp_path).run(lambda heartbeat: (end, rows))
    finally:
        sa.event.remove(sales_pg, "after_cursor_execute", observe)
    assert len(results) == 1 and 1 <= results[0] <= 256


def test_projection_preserves_multiset_all_types_and_session_independent_dates(sales_pg):
    table = sa.table(
        "projection_probe",
        sa.column("dataset_version_id", sa.Text),
        sa.column("label", sa.Text),
        sa.column("amount", sa.Numeric),
        sa.column("quantity", sa.BigInteger),
        sa.column("day", sa.Date),
        sa.column("moment", sa.DateTime(timezone=True)),
    )
    stamp = datetime(2026, 12, 1, 3, 2, 1, 500, timezone(timedelta(hours=8)))
    sample = dict(
        label='逗号,"引号"\\换行\n📦' + "".join(map(chr, range(1, 32))) + "\u2028",
        amount=Decimal("-123456789012345678901234567890.00000000000000012300"),
        quantity=-2,
        day=date(2026, 10, 28),
        moment=stamp,
    )
    empty = dict(sample, label="", amount=Decimal("0.000"), quantity=0, moment=None)
    missing = dict(empty, label=None)
    with sales_pg.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TEMP TABLE projection_probe (dataset_version_id text, label text, "
                "amount numeric, quantity bigint, day date, moment timestamptz)"
            )
        )
        conn.execute(
            table.insert(),
            [dict(row, dataset_version_id="v") for row in (sample, empty, sample, missing)],
        )
        conn.execute(sa.text("SET LOCAL datestyle TO 'German, DMY'"))
        conn.execute(sa.text("SET LOCAL timezone TO 'Pacific/Auckland'"))
        expected = [missing, sample, empty, dict(sample, moment=stamp.astimezone(UTC))]
        storage.verify_stored_projection(conn, table, "v", expected)
        storage.verify_stored_projection(conn, table, "absent", [])
        mutations = [
            [],
            expected[:-1],
            [*expected, sample],
            [missing, sample, empty, empty],
            [dict(missing, label="null"), *expected[1:]],
            [missing, dict(sample, quantity="-2"), *expected[2:]],
            [
                missing,
                dict(sample, amount=Decimal("-123456789012345678901234567890.0000000000000001230")),
                *expected[2:],
            ],
            [missing, dict(sample, day=date(2026, 10, 29)), *expected[2:]],
            [missing, dict(sample, moment=stamp + timedelta(microseconds=1)), *expected[2:]],
            [missing, {k: v for k, v in sample.items() if k != "label"}, *expected[2:]],
        ]
        for altered in mutations:
            with pytest.raises(ValueError, match="STORED_PROJECTION_MISMATCH"):
                storage.verify_stored_projection(conn, table, "v", altered)
        # 原逐字段复核区分 Decimal 的小数位：PG 可保存很小的负指数，却不能保存正指数。
        precise = dict(sample, amount=Decimal("1.2300E-15"))
        whole = dict(sample, amount=Decimal("1000"))
        conn.execute(
            table.insert(), [dict(r, dataset_version_id="scale") for r in (precise, whole)]
        )
        storage.verify_stored_projection(conn, table, "scale", [whole, precise])
        with pytest.raises(ValueError, match="STORED_PROJECTION_MISMATCH"):
            storage.verify_stored_projection(
                conn, table, "scale", [precise, dict(whole, amount=Decimal("1E+3"))]
            )


@pytest.mark.parametrize("shared", [False, True])
def test_changed_stored_value_rejects_publication_and_preserves_previous_head(
    sales_pg,
    tmp_path,
    monkeypatch,
    shared,
):
    monkeypatch.setenv("CONTENT_REUSE_ENABLED", str(shared).lower())
    store = storage.ProductBoardStore(sales_pg, tmp_path)
    prior = store.run(lambda hb: candidate())
    table = "shared_product_daily_facts" if shared else "product_daily_facts"
    with sales_pg.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION damage_projection() RETURNS trigger LANGUAGE plpgsql "
                "AS $$ BEGIN NEW.source_product_name := '写入时被改'; RETURN NEW; END $$"
            )
        )
        conn.execute(
            sa.text(
                f"CREATE TRIGGER damage_projection BEFORE INSERT ON public.{table} "
                "FOR EACH ROW EXECUTE FUNCTION damage_projection()"
            )
        )
    with pytest.raises(ValueError, match="STORED_PROJECTION_MISMATCH"):
        store.run(lambda hb: candidate(amount="47.25"))
    with sales_pg.connect() as conn:
        assert (
            dict(
                conn.execute(sa.text("SELECT dataset_code,version_id FROM current_datasets")).all()
            )
            == prior["versions"]
        )
