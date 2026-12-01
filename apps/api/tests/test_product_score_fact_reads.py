"""后台评分应保留实际 PostgreSQL 行序、数值和校准，按链接有界读取两类来源。"""

from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.modules.product_board.repository import CODES, snapshot
from app.modules.product_board.storage import ProductBoardStore
from app.modules.product_scoring import publisher, service
from app.modules.product_scoring.features import observations
from app.modules.product_scoring.model import build_calibration, score_observation
from app.modules.product_scoring.query import published_scores
from tests.test_product_scoring_publication import inputs

pytest_plugins = ["tests.sales_pg_support"]

OLD_SCORE_PRODUCER = "43bcc8de73d7365ff1c70ea179259e1a70319c0b13ba78c40c777be685911e2d"


@contextmanager
def score_fact_reads(engine):
    reads = {}

    def observe(conn, cursor, statement, parameters, context, many):
        for code, table in (
            ("product_daily", "read_product_daily_facts"),
            ("product_promotion", "read_product_promotion_records"),
        ):
            if f"FROM public.{table} " in statement:
                reads.setdefault(code, []).append(
                    (bool(getattr(cursor, "name", None)), {col.name for col in cursor.description})
                )

    sa.event.listen(engine, "after_cursor_execute", observe)
    try:
        yield reads
    finally:
        sa.event.remove(engine, "after_cursor_execute", observe)


@pytest.mark.parametrize("shared", [False, True])
def test_scoring_uses_bounded_metric_reads_with_the_full_original_score_and_calibration(
    sales_pg, tmp_path, monkeypatch, shared
):
    monkeypatch.setenv("CONTENT_REUSE_ENABLED", str(shared).lower())
    end, data = inputs()
    daily, ads = data["product_daily"], data["product_promotion"]
    daily[0]["product_revenue"] = Decimal("123456789012345678901.0000")
    daily[0]["favorites"] = None
    ads[0]["spend"] = Decimal("0.00000")
    for key in ("同日-β", "A-02"):
        ads.append(
            dict(
                ads[0],
                source_row_key=key,
                source_record_id=key,
                source_product_name=key,
                spend=Decimal("0.0000100"),
            )
        )
    # 数仓保存较长前期和去年行，评分只读取本期 60 日。
    for offset in (60, 365):
        day, key = end - timedelta(days=offset), f"history-{offset}"
        daily.append(
            dict(
                daily[0],
                source_row_key=key,
                source_record_id=key,
                source_dt_raw=str(day),
                business_date=day,
            )
        )
        if offset == 365:
            ads.append(
                dict(
                    ads[0],
                    source_row_key=key,
                    source_record_id=key,
                    source_dt_raw=str(day),
                    source_start_dt_raw=str(day),
                    period_start=day,
                    period_end=day,
                )
            )
    ProductBoardStore(sales_pg, tmp_path / "inputs").run(lambda hb: (end, data))
    with snapshot(sales_pg) as repo:
        start = end - timedelta(days=59)
        products, promotions = repo.rows(start, end), repo.rows(start, end, ads=True)
        ranges = [(start, end)]
        historical = observations(products, promotions, repo.profiles(), ranges)
        calibration = build_calibration(
            historical, as_of_date=end, authorized_ranges=ranges, favorites_additive=True
        )
        expected_scores = [
            dict(
                score_observation(row, calibration),
                listing_id=row["listing_id"],
                raw_features=row["raw_features"],
                category=row["category"],
            )
            for row in sorted(historical, key=lambda item: item["listing_id"])
            if row["window_end"] == end and row["level"] == "新品"
        ]
        daily_fields = (
            "listing_id",
            "source_shop_id",
            "source_product_id",
            "business_date",
            "visitors",
            "product_revenue",
            "units",
            "orders",
            "favorites",
            "buyers",
        )
        ad_fields = (
            "source_row_key",
            "listing_id",
            "period_start",
            "impressions",
            "clicks",
            "spend",
            "attributed_revenue",
            "attributed_deals",
        )

        def compare_ordered_rows(actual_daily, actual_ads, profiles, periods):
            for actual, original, fields in (
                (actual_daily, products, daily_fields),
                (actual_ads, promotions, ad_fields),
            ):
                assert service.digest([[r[k] for k in fields] for r in actual]) == service.digest(
                    [[r[k] for k in fields] for r in original]
                )
            return observations(actual_daily, actual_ads, profiles, periods)

        monkeypatch.setattr(service, "observations", compare_ordered_rows)
        with score_fact_reads(sales_pg) as reads:
            result = service.build_bundle(repo)
        assert service.digest(result) == service.digest(
            dict(
                inputs={code: repo.params[code] for code in CODES},
                start=start,
                end=end,
                calibration=calibration,
                scores=expected_scores,
                parameters=service.parameters(),
                producer=service.producer_hash(),
            )
        )
        assert reads.keys() == {"product_daily", "product_promotion"}
        group = {"listing_id", "positions", "days"}
        assert reads["product_daily"] == [
            (True, group | {"source_shop_id", "source_product_id", *daily_fields[4:]})
        ]
        assert reads["product_promotion"] == [(True, group | {"source_row_key", *ad_fields[3:]})]


def test_published_old_scores_stay_identical_only_for_the_verified_reader_and_inputs(
    sales_pg, tmp_path, monkeypatch
):
    end, data = inputs()
    store = ProductBoardStore(sales_pg, tmp_path / "source")
    store.run(lambda hb: (end, data))
    with monkeypatch.context() as previous:
        previous.setattr(service, "producer_hash", lambda: OLD_SCORE_PRODUCER)
        previous.setattr(publisher, "producer_hash", lambda: OLD_SCORE_PRODUCER)
        publisher.publish_scores(sales_pg, archive_root=tmp_path / "scores")
        with snapshot(sales_pg) as repo:
            old_display = published_scores(repo)
    assert old_display[1] == "trial_active" and len(old_display[0]) == 13
    with snapshot(sales_pg) as repo:
        assert service.digest(published_scores(repo)) == service.digest(old_display)
        with monkeypatch.context() as future:
            future.setattr(service, "producer_hash", lambda: "f" * 64)
            assert published_scores(repo) == ({}, "pending_recompute")
    data["product_daily"][0]["orders"] = 999
    store.run(lambda hb: (end, data))
    with snapshot(sales_pg) as repo:
        assert published_scores(repo) == ({}, "pending_recompute")


def test_score_standard_with_different_producer_is_rejected_even_when_edges_match(
    sales_pg, tmp_path, monkeypatch
):
    ProductBoardStore(sales_pg, tmp_path / "source").run(lambda hb: inputs())
    version = publisher._version

    def mixed(c, tables, code, fingerprint, producer, evidence, *, rule=None):
        if code == "score_standards":
            producer = OLD_SCORE_PRODUCER
        return version(c, tables, code, fingerprint, producer, evidence, rule=rule)

    with monkeypatch.context() as patch:
        patch.setattr(publisher, "_version", mixed)
        publisher.publish_scores(sales_pg, archive_root=tmp_path / "scores")
    with snapshot(sales_pg) as repo:
        assert repo.versions["product_scores"]["producer_revision"] == service.producer_hash()
        assert repo.versions["score_standards"]["producer_revision"] == OLD_SCORE_PRODUCER
        assert (
            repo.c.scalar(
                sa.text(
                    "SELECT input_version_id FROM version_inputs "
                    "WHERE output_version_id=:v AND input_role='standard'"
                ),
                {"v": repo.params["product_scores"]},
            )
            == repo.params["score_standards"]
        )
        assert published_scores(repo) == ({}, "pending_recompute")


def test_standard_with_a_different_calibration_window_cannot_supply_current_scores(
    sales_pg, tmp_path, monkeypatch
):
    ProductBoardStore(sales_pg, tmp_path / "source").run(lambda hb: inputs())
    write_edges = publisher._edges

    def shortened_history(c, tables, output, edges):
        changed = [
            (role, vid, start + timedelta(days=1) if role == "product_history" else start, end)
            for role, vid, start, end in edges
        ]
        write_edges(c, tables, output, changed)

    monkeypatch.setattr(publisher, "_edges", shortened_history)
    publisher.publish_scores(sales_pg, archive_root=tmp_path / "scores")
    with snapshot(sales_pg) as repo:
        assert published_scores(repo) == ({}, "pending_recompute")
