"""首页真实读接口的版本准备、跨日、限流和失败恢复。"""

from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from threading import Event, Lock
from time import monotonic, sleep

from fastapi.testclient import TestClient
from sqlalchemy import event

from app import main
from app.api import aftersales, product_board, promotion
from app.core import overview_cache
from app.core.config import Settings
from app.core.database_diagnostics import request_database_metrics
from app.core.overview_cache import DefaultOverviewCache
from app.modules.product_board.repository import BoardError
from app.modules.promotion import diagnosis as diagnosis_rules
from tests.test_aftersales_api import publish as publish_report
from tests.test_product_board_api import default_params
from tests.test_promotion_api import publish_products
from tests.test_promotion_query_performance import promotion_row

pytest_plugins = ["tests.sales_pg_support"]
HEALTH = "/health/homepage-preparation"
RISKS = "/api/v1/products/risks"
OVERVIEW = "/api/v1/promotion/overview"
DIAGNOSIS = "/api/v1/promotion/diagnosis"
REPORT = "/api/v1/aftersales/overview"
DAY = date(2026, 10, 27)


def publish_ads(engine, root, spend="3"):
    publish_products(
        engine,
        root,
        [promotion_row(DAY - timedelta(days=7), spend="2"), promotion_row(DAY, spend=spend)],
    )


def daily_params(client):
    meta = client.get("/api/v1/promotion/meta", params={"mode": "product"}).json()
    return dict(
        mode="product",
        date_from=meta["data"]["date_to"],
        date_to=meta["data"]["date_to"],
        data_version=meta["meta"]["data_version"],
    )


def trace_computations(monkeypatch):
    calls = Counter()
    for module, name in (
        (product_board, "risk_feed"),
        (promotion, "overview"),
        (promotion, "diagnosis"),
        (aftersales, "overview"),
    ):
        original = getattr(module, name)

        def counted(repo, query, *, _original=original, _name=name, **kwargs):
            calls[(_name, repo.token, query, kwargs.get("detail"))] += 1
            return _original(repo, query, **kwargs)

        monkeypatch.setattr(module, name, counted)
    return calls


def wait_ready(client):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        result = client.get(HEALTH)
        assert result.status_code == 200
        if result.json() == {"status": "ready"}:
            return
        sleep(0.02)
    raise AssertionError("预热未全部完成")


def test_cold_then_repeated_home_requests_keep_exact_scope_version_and_detail(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    calls = trace_computations(monkeypatch)
    with TestClient(main.create_app(Settings(_env_file=None, database_url=""))) as client:
        client.app.state.engine = sales_pg
        risk_params, ad_params = default_params(client), daily_params(client)
        assert (risk_params["date_to"] - risk_params["date_from"]).days == 30
        requests = (
            (RISKS, risk_params),
            (OVERVIEW, ad_params),
            (DIAGNOSIS, ad_params | {"detail": "alerts"}),
        )
        prepared = {}
        for path, params in requests:
            first, repeat = (client.get(path, params=params) for _ in range(2))
            assert first.status_code == repeat.status_code == 200
            assert first.json()["data"] == repeat.json()["data"]
            assert first.json()["meta"]["data_version"] == params["data_version"]
            assert repeat.json()["meta"]["request_id"] != first.json()["meta"]["request_id"]
            prepared[path] = first.json()["data"]
        assert sum(calls.values()) == 3
        # 三个结果都不按 page 截断；非默认分页参数经过原查询，可逐字段核对缓存投影。
        for path, params in requests:
            direct = client.get(path, params=params | {"page": 2})
            assert direct.json()["data"] == prepared[path]
        assert sum(calls.values()) == 6

        risk = client.get(RISKS, params=risk_params | {"category": "不存在"})
        historical = client.get(
            OVERVIEW,
            params=ad_params
            | {
                "date_from": "2026-10-20",
                "date_to": "2026-10-20",
            },
        )
        display = client.get(OVERVIEW, params=ad_params | {"detail": "display"})
        full = client.get(DIAGNOSIS, params=ad_params)
        assert risk.json()["data"]["counts"]["selected"] == 0
        assert historical.json()["data"]["metrics"]["spend"]["value"] == "2"
        assert "coverage" not in display.json()["data"]["series"][0]
        assert full.json()["data"]["products"]
        assert client.get(OVERVIEW, params=ad_params | {"shop_id": "unknown"}).status_code == 422
        assert client.get(RISKS, params=risk_params | {"page_size": 999}).status_code == 422
        publish_ads(sales_pg, tmp_path, spend="8")
        for path, params in ((RISKS, risk_params), (OVERVIEW, ad_params), (DIAGNOSIS, ad_params)):
            assert client.get(path, params=params).status_code == 409
        fresh = client.get(OVERVIEW, params=daily_params(client))
        assert fresh.json()["data"]["metrics"]["spend"]["value"] == "8"


def test_prewarm_prepares_all_normal_routes_and_health_does_no_sql(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    publish_report(sales_pg)
    calls = trace_computations(monkeypatch)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    # 热请求之间没有后台巡检，可单独计量就绪探针。
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 30)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        wait_ready(client)
        checkouts = []

        def checkout(*args):
            checkouts.append(1)

        event.listen(sales_pg, "checkout", checkout)
        try:
            assert client.get(HEALTH).json() == {"status": "ready"}
            assert not checkouts
            groups = app.state.homepage_preparations
            assert (
                product_board.prewarm_products(sales_pg, app.state, groups["products"])[1] is None
            )
            assert promotion.prewarm_promotion(sales_pg, app.state, groups["promotion"])[1] is None
            assert (
                aftersales.prewarm_aftersales_overview(
                    sales_pg,
                    app.state.aftersales_overview_cache,
                    None,
                    preparation=groups["aftersales"],
                )[1]
                is None
            )
            assert len(checkouts) == 3  # 一次巡检每域各借还一次，新增三项不另开巡检。
        finally:
            event.remove(sales_pg, "checkout", checkout)
        prepared = calls.copy()
        assert sum(prepared.values()) == 5  # 商品风险、两份推广总览、推广告警、售后默认报告。
        ad = daily_params(client)
        for path, params in (
            (RISKS, default_params(client)),
            (OVERVIEW, ad),
            (DIAGNOSIS, ad | {"detail": "alerts"}),
            (REPORT, {"report_id": "report1"}),
        ):
            assert client.get(path, params=params).status_code == 200
        assert calls == prepared
        publish_ads(sales_pg, tmp_path, spend="8")
        pending = client.get("/api/v1/promotion/meta?mode=product&homepage=true")
        assert (
            pending.status_code == 503 and pending.json()["error"]["code"] == "HOMEPAGE_PREPARING"
        )
        fresh = daily_params(client)
        assert fresh["data_version"] != ad["data_version"]


def test_no_observed_promotion_day_or_aftersales_report_has_no_default_to_prepare(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_products(sales_pg, tmp_path, [])
    calls = trace_computations(monkeypatch)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        wait_ready(client)
        observed = client.get(
            "/api/v1/promotion/meta", params={"mode": "product", "homepage": True}
        ).json()["data"]
        assert observed["date_to"] is None and observed["observed_rows"] == "0"
        reports = client.get("/api/v1/aftersales/meta", params={"homepage": True}).json()["data"]
        assert reports["default_report_id"] is None
        assert client.get(HEALTH).json() == {"status": "ready"}
        assert {name for name, *_ in calls} == {"risk_feed"}


def test_homepage_metadata_reports_preparation_during_publish_without_waiting_for_a_build(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    publish_report(sales_pg)
    changed, started, release = Event(), Event(), Event()
    original = product_board.risk_feed

    def delayed(repo, q):
        if changed.is_set():
            started.set()
            assert release.wait(8)
        return original(repo, q)

    monkeypatch.setattr(product_board, "risk_feed", delayed)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 0.03)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    urls = (
        "/api/v1/products/meta?homepage=true",
        "/api/v1/promotion/meta?mode=product&homepage=true",
        "/api/v1/aftersales/meta?homepage=true",
    )
    with TestClient(app) as client:
        wait_ready(client)
        changed.set()
        publish_ads(sales_pg, tmp_path, spend="8")
        try:
            assert started.wait(3)
            publish_ads(sales_pg, tmp_path, spend="9")
            publish_report(sales_pg, suffix="2", end=DAY + timedelta(days=1))
            for url in urls:
                result = client.get(url)
                assert result.status_code == 503
                error = result.json()["error"]
                assert error["code"] == "HOMEPAGE_PREPARING" and "准备" in error["message"]
                assert error["request_id"] == result.headers["X-Request-ID"]
            assert sales_pg.pool.checkedout() == 1
            assert client.get("/api/v1/products/meta").status_code == 200
            assert client.get("/api/v1/aftersales/meta?report_id=report1&homepage=true").is_success
        finally:
            release.set()
        wait_ready(client)
        assert all(client.get(url).is_success for url in urls)


def test_unavailable_source_keeps_its_original_metadata_error(sales_pg, monkeypatch):
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        for url, code in (
            ("/api/v1/products/meta?homepage=true", "PRODUCTS_NOT_CONNECTED"),
            ("/api/v1/promotion/meta?mode=product&homepage=true", "PROMOTION_NOT_CONNECTED"),
        ):
            result = client.get(url)
            assert result.status_code == 503 and result.json()["error"]["code"] == code
        assert client.get("/api/v1/aftersales/meta?homepage=true").status_code == 200


def test_new_version_wakes_existing_worker_once_without_waiting_for_next_poll(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    started, release = Event(), Event()
    inputs, checks = [], []
    original_feed, original_snapshot = product_board.risk_feed, product_board.snapshot

    def pause_next_build(repo, q):
        inputs.append(repo.token)
        if len(inputs) > 1:
            started.set()
            assert release.wait(5)
        return original_feed(repo, q)

    @contextmanager
    def count_polls(engine, token=None):
        if token is None and request_database_metrics.get() is None:
            checks.append(1)
        with original_snapshot(engine, token) as repo:
            yield repo

    monkeypatch.setattr(product_board, "risk_feed", pause_next_build)
    monkeypatch.setattr(product_board, "snapshot", count_polls)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 120)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    url = "/api/v1/products/meta?homepage=true"
    with TestClient(app) as client:
        wait_ready(client)
        publish_ads(sales_pg, tmp_path, spend="8")
        try:
            assert client.get(url).status_code == 503
            assert started.wait(2)
            assert all(client.get(url).status_code == 503 for _ in range(5))
        finally:
            release.set()
        wait_ready(client)
        assert client.get(url).is_success
        assert len(inputs) == len(checks) == 2


def test_failed_poll_allows_verified_same_version_hot_read_but_not_changed_inputs(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    broken, failed = Event(), Event()
    original = product_board.snapshot
    calls = trace_computations(monkeypatch)

    @contextmanager
    def fail_background_only(engine, token=None):
        if broken.is_set() and token is None and request_database_metrics.get() is None:
            failed.set()
            raise BoardError("DATABASE_BUSY", 503)
        with original(engine, token) as repo:
            yield repo

    monkeypatch.setattr(product_board, "snapshot", fail_background_only)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 0.03)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        wait_ready(client)
        prepared = calls.copy()
        broken.set()
        assert failed.wait(3)
        deadline = monotonic() + 2
        while client.get(HEALTH).json()["status"] == "ready":
            assert monotonic() < deadline
        assert client.get("/api/v1/products/meta?homepage=true").status_code == 200
        assert client.get(RISKS, params=default_params(client)).is_success
        assert calls == prepared
        publish_ads(sales_pg, tmp_path, spend="8")
        changed = client.get("/api/v1/products/meta?homepage=true")
        assert (
            changed.status_code == 503 and changed.json()["error"]["code"] == "HOMEPAGE_PREPARING"
        )
        broken.clear()
        wait_ready(client)


def test_optional_historical_report_failure_preserves_default_readiness_and_retries_only_history(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    publish_report(sales_pg)
    publish_report(sales_pg, suffix="2", end=DAY + timedelta(days=1))
    failed, recovered = Event(), Event()
    calls = Counter()
    original = aftersales.overview

    def fail_once(repo, q):
        calls[q.report_id] += 1
        if q.report_id == "report1" and not failed.is_set():
            failed.set()
            raise RuntimeError("temporary historical read failure")
        data = original(repo, q)
        if q.report_id == "report1":
            recovered.set()
        return data

    monkeypatch.setattr(aftersales, "overview", fail_once)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 0.03)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        assert failed.wait(3)
        assert client.get(HEALTH).json() == {"status": "ready"}
        assert client.get("/api/v1/aftersales/meta?homepage=true").is_success
        assert recovered.wait(3)
        assert calls == {None: 1, "report1": 2}


def test_unadmitted_success_keeps_old_cache_entry_and_returns_complete_result():
    cache = DefaultOverviewCache(max_bytes=3)
    cache.get_or_compute("previous", lambda: b"old")
    assert cache.get_or_compute("current", lambda: b"long") == b"long"
    assert cache.get("current") is None
    assert cache.get("previous") == b"old"


def test_one_failed_homepage_read_does_not_replay_for_each_waiting_request(monkeypatch):
    cache = DefaultOverviewCache(compute_slot=Lock())
    owner_started, all_joined, release = Event(), Event(), Event()
    waiting, attempts = [], []

    class ObservedFuture(Future):
        def result(self, timeout=None):
            waiting.append(1)
            if len(waiting) == 4:
                all_joined.set()
            return super().result(timeout)

    monkeypatch.setattr(overview_cache, "Future", ObservedFuture)

    def unavailable():
        attempts.append(1)
        owner_started.set()
        assert release.wait(3)
        raise RuntimeError("temporary failure")

    with ThreadPoolExecutor(max_workers=5) as pool:
        owner = pool.submit(cache.get_or_compute, "version", unavailable)
        try:
            assert owner_started.wait(1)
            waiters = [pool.submit(cache.get_or_compute, "version", unavailable) for _ in range(4)]
            assert all_joined.wait(2)
        finally:
            release.set()
        assert all(str(f.exception(1)) == "temporary failure" for f in (owner, *waiters))
    assert attempts == [1]
    assert cache.get_or_compute("version", lambda: b"recovered") == b"recovered"


def test_publish_during_last_cold_read_cannot_admit_previous_version_as_ready(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    started, release = Event(), Event()
    original = product_board.risk_feed

    def delayed(repo, q):
        started.set()
        assert release.wait(5)
        return original(repo, q)

    monkeypatch.setattr(product_board, "risk_feed", delayed)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 30)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        try:
            assert started.wait(3)
            publish_ads(sales_pg, tmp_path, spend="8")
        finally:
            release.set()
        # 等待同一后台名额轮过另两域；商品此时尚未准备新发布的经营结果。
        deadline = monotonic() + 3
        while not all(
            app.state.homepage_preparations[k].ready() for k in ("promotion", "aftersales")
        ):
            assert monotonic() < deadline
            sleep(0.01)
        assert client.get(HEALTH).json() == {"status": "preparing"}


def test_unadmitted_or_failed_build_is_retried_before_reporting_ready(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    attempts, second_attempt = [], Event()
    original = product_board.risk_feed

    def sometimes_broken(repo, query):
        attempts.append(repo.token)
        if len(attempts) == 1:
            raise RuntimeError("synthetic failure")
        second_attempt.set()
        return original(repo, query)

    monkeypatch.setattr(product_board, "risk_feed", sometimes_broken)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 0.03)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    app.state.product_risk_cache.max_bytes = 1
    with TestClient(app) as client:
        assert second_attempt.wait(3)
        result = client.get(RISKS, params=default_params(client))
        assert result.status_code == 200 and "evaluation_date" in result.json()["data"]
        assert client.get(HEALTH).json() == {"status": "preparing"}
        deadline = monotonic() + 2
        while not client.get("/api/v1/products/meta?homepage=true").is_success:
            assert monotonic() < deadline
        previous_count = len(attempts)
        for _ in range(2):
            product_board.prewarm_products(
                sales_pg, app.state, app.state.homepage_preparations["products"]
            )
        assert len(attempts) == previous_count
        app.state.product_risk_cache.max_bytes = DefaultOverviewCache.MAX_BYTES
        wait_ready(client)
        assert len(attempts) >= 3


def test_diagnosis_midnight_prepares_changed_window_without_a_new_input_version(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)

    class Clock(datetime):
        day = 27

        @classmethod
        def now(cls, tz):
            return cls(2026, 10, cls.day, 0, 1, tzinfo=tz)

    monkeypatch.setattr(diagnosis_rules, "datetime", Clock)
    calls = trace_computations(monkeypatch)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 0.03)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client:
        wait_ready(client)
        params = daily_params(client) | {"detail": "alerts"}

        def cutoff():
            return client.get(DIAGNOSIS, params=params).json()["data"]["current_window"]["end"]

        assert cutoff() == "2026-10-26"
        Clock.day = 28
        wait_ready(client)
        assert cutoff() == "2026-10-27"
        Clock.day = 29
        assert cutoff() == "2026-10-27"
        assert sum(n for (name, *_), n in calls.items() if name == "diagnosis") == 2


def test_cold_homepage_waiters_release_connections_and_filters_remain_independent(
    sales_pg,
    tmp_path,
    monkeypatch,
):
    publish_ads(sales_pg, tmp_path)
    publish_report(sales_pg)
    started, release = Event(), Event()
    original_risk = product_board.risk_feed
    calls = []

    def slow_default_risk(repo, q):
        if not q.category:
            calls.append(q)
            started.set()
            assert release.wait(5)
        return original_risk(repo, q)

    monkeypatch.setattr(product_board, "risk_feed", slow_default_risk)
    with TestClient(main.create_app(Settings(_env_file=None, database_url=""))) as client:
        client.app.state.engine = sales_pg
        risk_params, ad_params = default_params(client), daily_params(client)

        def validation_finished(module):
            done = Event()
            original = module.snapshot

            @contextmanager
            def tracked(*args, **kwargs):
                with original(*args, **kwargs) as repo:
                    yield repo
                done.set()

            monkeypatch.setattr(module, "snapshot", tracked)
            return done

        with ThreadPoolExecutor(max_workers=4) as pool:
            owner = pool.submit(client.get, RISKS, params=risk_params)
            try:
                assert started.wait(2)
                completed = [validation_finished(m) for m in (product_board, promotion, aftersales)]
                futures = [
                    pool.submit(client.get, path, params=params)
                    for path, params in (
                        (RISKS, risk_params),
                        (OVERVIEW, ad_params),
                        (REPORT, {"report_id": "report1"}),
                    )
                ]
                assert all(done.wait(1) for done in completed)
                assert not any(f.done() for f in futures)
                assert sales_pg.pool.checkedout() == 1
                filtered = client.get(RISKS, params=risk_params | {"category": "不存在"})
                assert filtered.json()["data"]["counts"]["selected"] == 0
            finally:
                release.set()
            assert owner.result().status_code == 200
            assert [f.result().status_code for f in futures] == [200, 200, 200]
            assert len(calls) == 1


def test_background_and_foreground_share_default_report_without_holding_connections(
    sales_pg,
    monkeypatch,
):
    publish_report(sales_pg)
    started, release = Event(), Event()
    calls = []
    original = aftersales.overview

    def delayed(repo, q):
        calls.append(repo.token)
        started.set()
        assert release.wait(5)
        return original(repo, q)

    monkeypatch.setattr(aftersales, "overview", delayed)
    monkeypatch.setattr(main, "build_engine", lambda _: sales_pg)
    monkeypatch.setattr(main, "OVERVIEW_PREWARM_INTERVAL", 30)
    app = main.create_app(Settings(_env_file=None, app_env="production", database_url=""))
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as pool:
        try:
            assert started.wait(3)
            validated = []
            done = Event()
            original_snapshot = aftersales.snapshot

            @contextmanager
            def tracked(*args, **kwargs):
                with original_snapshot(*args, **kwargs) as repo:
                    yield repo
                validated.append(True)
                if len(validated) == 2:
                    done.set()

            monkeypatch.setattr(aftersales, "snapshot", tracked)
            implicit = pool.submit(client.get, REPORT)
            explicit = pool.submit(client.get, REPORT, params={"report_id": "report1"})
            assert done.wait(2)
            assert sales_pg.pool.checkedout() == 1
        finally:
            release.set()
        for result in (implicit, explicit):
            response = result.result()
            assert response.status_code == 200
            assert response.json()["data"]["report"]["id"] == "report1"
        assert len(calls) == 1
