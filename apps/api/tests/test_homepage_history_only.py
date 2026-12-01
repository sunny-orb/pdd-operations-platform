"""只有比较期资料时，首页仍能准备；来源历史、当前展示窗和实际观察日分别核对。"""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import main
from app.core.config import Settings
from app.modules.product_board.query import BoardQuery, risk_feed
from app.modules.product_board.repository import CODES, Repository
from app.modules.product_board.repository import snapshot as product_snapshot
from app.modules.product_board.source import normalize
from app.modules.product_board.storage import ProductBoardStore
from app.modules.promotion.repository import snapshot as promotion_snapshot
from tests.test_homepage_preparation import wait_ready
from tests.test_product_board_storage import candidate
from tests.test_promotion_query_performance import promotion_row

pytest_plugins = ["tests.sales_pg_support"]


@pytest.mark.parametrize(
    "product_age,ad_age",
    [(365, 365), (80, None), (0, 365), (2, 1)],
    ids=["previous-year-only", "product-previous-period-only", "ads-history", "current-days"],
)
def test_publication_dates_and_ready_homepage_keep_actual_observations(
    sales_pg, tmp_path, monkeypatch, product_age, ad_age
):
    end, inputs = candidate()
    daily = end - timedelta(days=product_age) if product_age is not None else None
    ad = end - timedelta(days=ad_age) if ad_age is not None else None
    inputs["product_daily"] = normalize(
        "product_daily",
        [
            dict(
                z_id=1,
                shop_id="663599807",
                spu_id="123",
                dt=str(daily),
                time_granularity="day",
                transaction_amount="19.50",
            )
        ]
        if daily
        else [],
        end,
    )
    inputs["product_promotion"] = normalize(
        "product_promotion", [promotion_row(ad)] if ad else [], end
    )
    ProductBoardStore(sales_pg, tmp_path).run(lambda hb: (end, inputs))
    selectable_start = end - timedelta(days=59)
    current_daily = daily if daily and daily >= selectable_start else None
    current_ad = ad if ad and ad >= selectable_start else None
    with product_snapshot(sales_pg) as repo:
        assert repo.start == selectable_start
        assert repo.end == (current_daily or end)
        if daily:
            assert str(repo.rows(daily, daily)[0]["product_revenue"]) == "19.50"
    with promotion_snapshot(sales_pg, "product") as repo:
        assert repo.end == current_ad
        if ad:
            assert len(repo.rows_for_windows([(ad, ad)])) == 1
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        wait_ready(client)
        pm = client.get("/api/v1/products/meta?homepage=true").json()["data"]
        primary = next(source for source in pm["sources"] if source["dataset"] == "product_daily")
        assert pm["date_from"] == str(selectable_start) and pm["date_to"] == str(
            current_daily or end
        )
        assert primary["observed_through"] == (str(daily) if daily else None)
        assert pm["observed_rows"] == ("1" if current_daily or product_age == 365 else "0")
        day = dict(date_from=pm["date_to"], date_to=pm["date_to"], data_version=pm["data_version"])
        value = client.get("/api/v1/products/overview", params=day).json()["data"]
        assert value["metrics"]["revenue"]["value"] == ("19.50" if current_daily else None)
        assert value["observed_rows"] == ("1" if current_daily else "0")
        risk = client.get("/api/v1/products/risks", params=day).json()["data"]
        assert risk["latest_data_date"] == (str(daily) if daily else None)
        if not current_daily:
            assert risk["status"] == "empty" and risk["risks"] == []
        am = client.get("/api/v1/promotion/meta?mode=product&homepage=true").json()["data"]
        ad_source = next(s for s in am["sources"] if s["dataset"] == "product_promotion")
        assert (
            am["date_to"]
            == am["recommended_from"]
            == am["recommended_to"]
            == (str(current_ad) if current_ad else None)
        )
        assert am["observed_rows"] == ("1" if ad else "0")
        assert ad_source["observed_through"] == (str(ad) if ad else None)


def test_empty_legacy_read_model_has_no_observation_date(sales_pg):
    # 现行接收要求至少一条商品事实；直接验证空事实读库的既有期间回退。
    end, _ = candidate()
    versions = {code: dict(id=code, period_start=end, period_end=end) for code in CODES}
    with sales_pg.connect() as conn:
        repo = Repository(conn, versions, "empty")
        assert (repo.start, repo.end) == (end, end)
        risk = risk_feed(repo, BoardQuery(end, end))
        assert risk["status"] == "empty" and risk["latest_data_date"] is None
