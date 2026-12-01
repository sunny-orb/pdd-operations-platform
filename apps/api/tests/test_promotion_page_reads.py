"""推广完整页在发布版快照内的实际下行与原结果核对。"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa
from sqlalchemy import event

from app.modules.promotion import query
from app.modules.promotion.repository import snapshot
from tests.test_promotion_api import client_for, publish_products
from tests.test_promotion_query_performance import promotion_row

pytest_plugins = ["tests.sales_pg_support"]


def test_product_directory_and_page_transfer_listings_and_daily_totals(sales_pg, tmp_path):
    end = date(2026, 10, 27)
    raw = [
        dict(
            promotion_row(end - timedelta(days=i), product=product, name="款式"),
            id=f"{i}-{product}",
            total_cost="10.1000",
            transaction_amount="100.002",
        )
        for i in range(27)
        for product in ("901", "902")
    ]
    raw.append(dict(raw[0], id="extra", promotion_name="另外方式", transaction_amount=None))
    publish_products(sales_pg, tmp_path, raw)
    stats = []

    def observe(conn, cursor, sql, params, context, many):
        if "FROM public.read_product_promotion_records" in sql:
            stats.append((sql, cursor.rowcount))

    event.listen(sales_pg, "after_cursor_execute", observe)
    try:
        with snapshot(sales_pg, "product") as repo:
            q = query.PromotionQuery(repo.start, end, mode="product")
            directory = query.options(repo, q, catalog=True)
            identity_reads = [count for sql, count in stats if "source_product_name" in sql]
            assert directory["total"] == 2 and len(identity_reads) == 1
            assert identity_reads[0] <= 3
            # 原独立求和与批准的50位除法；全空不补0，同一日期的多方式分别计入。
            expected = query.day_item(repo.rows_for_windows([(end, end)]))
            stats.clear()
            result = query.days(repo, q)
            assert result["items"][0] == dict(date=end, **expected)
            assert result["items"][0]["spend"] == Decimal("30.3000")
            assert result["items"][0]["revenue"] == Decimal("200.004")
            assert len(result["items"]) == 25 and result["total"] == 27
            assert all("source_product_name" not in sql for sql, _ in stats)
            facts = [count for sql, count in stats if "spend" in sql]
            assert facts == [27]
    finally:
        event.remove(sales_pg, "after_cursor_execute", observe)


def test_diagnosis_groups_reuse_prepared_alerts_and_filtered_assessment(sales_pg, tmp_path):
    from app.api.promotion import prewarm_promotion
    from tests.test_promotion_diagnosis_loading import publish_many, scope

    publish_many(sales_pg, tmp_path)
    with client_for(sales_pg) as client:
        q = scope(client)
        state = client.app.state
        prewarm_promotion(sales_pg, state, state.homepage_preparations["promotion"])
        calls = []

        def trace(conn, cursor, sql, parameters, context, many):
            if "FROM public.read_product_promotion_records" in sql and "spend" in sql:
                calls.append(sql)

        event.listen(sales_pg, "after_cursor_execute", trace)
        try:
            summary = client.get("/api/v1/promotion/diagnosis", params=q | {"detail": "summary"})
            objects = "/api/v1/promotion/diagnosis/objects"
            flagged = client.get(objects, params=q | {"group": "flagged_products"})
            daily = client.get("/api/v1/promotion/overview", params=q | {"detail": "display"})
            assert summary.status_code == flagged.status_code == daily.status_code == 200
            assert "coverage" not in daily.json()["data"]["series"][0]
            assert not calls, "最新日摘要、异常清单、展示总览可直接从已准备完整投影提取"
            filtered = q | {"shop_id": "663599807"}
            first = client.get(
                "/api/v1/promotion/diagnosis", params=filtered | {"detail": "summary"}
            )
            page = client.get(objects, params=filtered | {"group": "products", "page": 2})
            search = client.get(
                objects, params=filtered | {"group": "products", "search": "验收商品2"}
            )
            assert first.status_code == page.status_code == search.status_code == 200
            assert first.json()["data"]["counts"]["products"] == 27
            assert [i["product_id"] for i in page.json()["data"]["items"]] == ["1001", "1000"]
            assert search.json()["data"]["total"] == 8
            assert len(calls) == 1, "筛选下的各组、翻页和检索复用同一次SOP计算"
            invalid = client.get(objects, params=filtered | {"date_from": "2020-01-01"})
            assert invalid.status_code == 422
            old = client.get(objects, params=filtered | {"data_version": "old"})
            assert old.status_code == 409
        finally:
            event.remove(sales_pg, "after_cursor_execute", trace)


def test_store_meta_and_page_only_read_current_scope_and_source_status(sales_pg, tmp_path):
    from app.modules.sales.datasets import SPECS
    from app.modules.sales.source_normalization import normalize_source
    from app.modules.sales.storage import ShopDailyStore
    from tests.test_sales_extended_sources import sample, window

    code = "shop_channel_product_promotion"
    rows = [
        sample(code, id=str(i), dt=str(date(2026, 9, 1) + timedelta(days=i))) for i in range(55)
    ]
    published = ShopDailyStore(
        sales_pg, archive_root=tmp_path / code, approved=window(), spec=SPECS[code]
    ).publish_candidate(normalize_source(code, rows, window()))
    with sales_pg.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO task_runs(id,job_code,request_ref,lock_key,status,queued_at) VALUES "
                "('later','sync_shop_channel_product_promotion','test','test','queued',clock_timestamp())"
            )
        )
        success = c.execute(
            sa.text(
                "SELECT finished_at FROM task_runs WHERE result_version_id=:vid "
                "AND status='succeeded' ORDER BY finished_at DESC LIMIT 1"
            ),
            dict(vid=published.version_id),
        ).scalar()
    calls = []

    def trace(conn, cursor, sql, parameters, context, many):
        calls.append((sql, cursor.rowcount))

    event.listen(sales_pg, "after_cursor_execute", trace)
    try:
        with snapshot(sales_pg, "store") as repo:
            meta = repo.metadata()
            assert meta["observed_rows"] == "55"
            src = meta["sources"][0]
            assert src["last_success_at"] == (success.isoformat() if success else None)
            assert src["latest_attempt"]["status"] == "queued"
            assert meta["sources"][1]["latest_attempt"] == {}
            assert meta["sources"][1]["status"] == "not_connected"
            assert len([sql for sql, _ in calls if "public.task_runs" in sql]) == 1
            assert all("spend" not in sql for sql, _ in calls)
            calls.clear()
            days = query.days(
                repo, query.PromotionQuery(repo.end - timedelta(days=2), repo.end, shop="663599807")
            )
            assert days["total"] == 3 and all(r["spend"] == Decimal("10.20") for r in days["items"])
            reads = [(sql, count) for sql, count in calls if "spend" in sql]
            assert len(reads) == 1 and reads[0][1] == 3
            assert "BETWEEN" in reads[0][0] and "source_shop_id=" in reads[0][0]
    finally:
        event.remove(sales_pg, "after_cursor_execute", trace)


@pytest.mark.parametrize("same_scope", [True, False])
def test_expired_diagnosis_waiters_never_start_delayed_computation(
    sales_pg, tmp_path, monkeypatch, same_scope
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Lock

    from app.api import promotion
    from app.core.overview_cache import DefaultOverviewCache
    from tests.test_promotion_diagnosis_loading import scope

    publish_products(sales_pg, tmp_path, [promotion_row(date(2026, 10, 27))])
    started, release = Event(), Event()
    calls = []
    original = promotion.diagnosis

    def blocked(repo, q, **kwargs):
        calls.append(q.shop)
        if len(calls) == 1:
            started.set()
            assert release.wait(4)
        return original(repo, q, **kwargs)

    monkeypatch.setattr(promotion, "diagnosis", blocked)
    with client_for(sales_pg) as client, ThreadPoolExecutor(max_workers=3) as pool:
        q = dict(scope(client), detail="summary", shop_id="663599807")
        requested = q if same_scope else q | {"shop_id": "799193231"}
        client.app.state.promotion_diagnosis_cache = DefaultOverviewCache(
            max_entries=3, compute_slot=Lock(), wait_seconds=0.35
        )
        path = "/api/v1/promotion/diagnosis"
        first = pool.submit(client.get, path, params=q)
        try:
            assert started.wait(2)
            waiters = [pool.submit(client.get, path, params=requested) for _ in range(2)]
            for waiter in waiters:
                expired = waiter.result(timeout=2)
                assert expired.status_code == 504
                assert expired.json()["error"]["code"] == "QUERY_TIMEOUT"
            assert calls == [q["shop_id"]]
        finally:
            release.set()
        assert first.result(timeout=2).status_code == 200
        assert calls == [q["shop_id"]]
        assert client.get(path, params=requested).status_code == 200
        assert calls == ([q["shop_id"]] if same_scope else [q["shop_id"], requested["shop_id"]])


@pytest.mark.parametrize(
    ("path", "params", "home_path", "home_detail"),
    [
        ("diagnosis", {"detail": "summary"}, "diagnosis", "alerts"),
        ("diagnosis/objects", {"group": "flagged_products"}, "diagnosis", "alerts"),
        ("overview", {"detail": "display"}, "overview", "full"),
    ],
)
def test_homepage_reuse_has_a_foreground_deadline_without_expiring_preparation(
    sales_pg, tmp_path, monkeypatch, path, params, home_path, home_detail
):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from threading import Event

    from app.api import promotion
    from tests.test_promotion_diagnosis_loading import scope

    publish_products(
        sales_pg, tmp_path, [promotion_row(date(2026, 10, 26)), promotion_row(date(2026, 10, 27))]
    )
    monkeypatch.setattr(promotion, "PAGE_READ_WAIT_SECONDS", 0.4, raising=False)
    with client_for(sales_pg) as client, ThreadPoolExecutor(max_workers=3) as workers:
        q = scope(client)
        state = client.app.state
        groups = state.homepage_preparations["promotion"]
        with snapshot(sales_pg, "product") as repo:
            recommended = promotion.default_product_display_query(repo)
            daily = promotion.daily_product_query(repo)
        version = q["data_version"]
        promotion.cached_product_overview(
            sales_pg, state.promotion_product_display_cache, recommended, version, "display"
        )
        if home_path == "diagnosis":
            promotion.cached_product_overview(
                sales_pg, state.promotion_homepage_cache, daily, version, "full"
            )

        owner_waiting, both_following = Event(), Event()
        original_admission = state.promotion_homepage_cache._compute_admission

        @contextmanager
        def admission(deadline):
            owner_waiting.set()
            if deadline is not None:
                assert both_following.wait(2)
            with original_admission(deadline):
                yield

        monkeypatch.setattr(state.promotion_homepage_cache, "_compute_admission", admission)

        calls = []
        for name in ("overview", "diagnosis"):
            original = getattr(promotion, name)

            def traced(*args, _call=original, _name=name, **kwargs):
                calls.append(_name)
                return _call(*args, **kwargs)

            monkeypatch.setattr(promotion, name, traced)
        prefix = "/api/v1/promotion/"
        with state.homepage_build_slot:
            foreground = workers.submit(client.get, prefix + path, params=q | params)
            assert owner_waiting.wait(2)
            # 已申请冷算的前台持有此 Future，确保首页用户与后台都真正加入同一次等待。
            (pending,) = state.promotion_homepage_cache._computing.values()
            original_result = pending.result
            joined = []

            def follow():
                joined.append(True)
                if len(joined) == 2:
                    both_following.set()
                return original_result()

            monkeypatch.setattr(pending, "result", follow)
            homepage = workers.submit(
                client.get, prefix + home_path, params=q | {"detail": home_detail}
            )
            prewarm = workers.submit(promotion.prewarm_promotion, sales_pg, state, groups)
            assert both_following.wait(2)
            timed_out = foreground.result(timeout=1.5)
            assert (
                timed_out.status_code == 504
                and timed_out.json()["error"]["code"] == "QUERY_TIMEOUT"
            )
            assert not homepage.done() and not prewarm.done() and calls == []
        source = homepage.result(timeout=3)
        assert source.status_code == 200
        assert prewarm.result(timeout=3)[0] == version and groups.ready()
        assert calls.count(home_path) == 1
        completed = calls.copy()
        warm = client.get(prefix + path, params=q | params)
        assert warm.status_code == 200 and calls == completed
        source_data, page_data = source.json()["data"], warm.json()["data"]
        if path == "overview":
            assert page_data == promotion.display_overview(source_data)
            assert "coverage" not in page_data["series"][0]
        elif path == "diagnosis":
            assert page_data["counts"] == source_data["counts"]
            assert page_data["flagged_products"] == source_data["flagged_products"][:1]
        else:
            assert page_data["items"] == source_data["flagged_products"][:25]
