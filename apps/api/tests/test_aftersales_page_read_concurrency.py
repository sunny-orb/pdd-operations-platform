"""正常售后页并发读相同已封版报告，第一批事实只读一次，等候不占库连接。"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
from threading import Event, Lock, get_ident

import pytest
import sqlalchemy as sa

from app.api import aftersales
from app.modules.aftersales.classification import rule_parameters
from app.modules.aftersales.read_cache import AftersalesCache
from app.modules.product_board.repository import BoardError
from tests.test_aftersales_api import client_for, publish

pytest_plugins = ["tests.sales_pg_support"]


@contextmanager
def observed_requests(engine, trace, checkin, resume):
    """测试结束先唤醒并等完请求，再解除真实连接池和 SQL 监测。"""
    sa.event.listen(engine, "before_cursor_execute", trace)
    sa.event.listen(engine, "checkin", checkin)
    try:
        with ThreadPoolExecutor(2) as pool:
            try:
                yield pool
            finally:
                resume.set()
    finally:
        sa.event.remove(engine, "before_cursor_execute", trace)
        sa.event.remove(engine, "checkin", checkin)


@pytest.mark.parametrize("report_id", [None, "report1"])
def test_cold_overview_and_analysis_share_frozen_rows_and_release_waiter_connection(
    sales_pg, report_id
):
    publish(sales_pg, rules=rule_parameters())
    publish(sales_pg, suffix="2", end=date(2026, 10, 28), rules=rule_parameters())
    scope = {"report_id": report_id} if report_id else {}
    blocked, released_connection, resume = Event(), Event(), Event()
    lock, reads, owner, validating = Lock(), Counter(), [], set()

    def trace(c, cursor, sql, params, context, many):
        if blocked.is_set() and get_ident() not in owner and "public.version_inputs i" in sql:
            validating.add(get_ident())
        if not getattr(cursor, "name", None) or "vid" not in (params or {}):
            return
        with lock:
            reads[params["vid"]] += 1
            first = not owner
            if first:
                owner.append(get_ident())
        if first:
            blocked.set()
            assert resume.wait(6)

    def checkin(dbapi, record):
        if get_ident() in validating and not resume.is_set():
            released_connection.set()

    with client_for(sales_pg) as client:

        def fetch(path):
            response = client.get(f"/api/v1/aftersales/{path}", params=scope)
            assert response.status_code == 200
            return response.json()

        expected = {path: fetch(path) for path in ("overview", "analysis")}
        client.app.state.aftersales_overview_cache = AftersalesCache()
        with observed_requests(sales_pg, trace, checkin, resume) as pool:
            analysis = pool.submit(fetch, "analysis")
            assert blocked.wait(3)
            overview = pool.submit(fetch, "overview")
            assert released_connection.wait(2)
            assert sales_pg.pool.checkedout() == 1
            resume.set()
            assert analysis.result() == expected["analysis"]
            assert overview.result() == expected["overview"]
            assert len(reads) == 3 and set(reads.values()) == {1}


@pytest.mark.parametrize("boundary", ["timeout", "publication", "owner_failure", "oversize"])
def test_historical_waiter_respects_timeout_version_and_cache_admission(
    sales_pg, monkeypatch, boundary
):
    publish(sales_pg, rules=rule_parameters())
    publish(sales_pg, suffix="2", end=date(2026, 10, 28), rules=rule_parameters())
    path = "/api/v1/aftersales/"
    blocked, checked_in, resume = Event(), Event(), Event()
    original_analysis = aftersales.analysis

    def delayed(repo, q):
        blocked.set()
        assert resume.wait(8)
        if boundary == "owner_failure":
            raise BoardError("DATABASE_BUSY", 503)
        return original_analysis(repo, q)

    with client_for(sales_pg) as client:
        scope = {"report_id": "report1"}
        expected = client.get(path + "overview", params=scope).json()
        scope["data_version"] = expected["meta"]["data_version"]
        cache = client.app.state.aftersales_overview_cache = AftersalesCache()
        if boundary == "oversize":
            cache.rows.max_bytes = 1
        if boundary == "timeout":
            monkeypatch.setattr(aftersales, "REPORT_ROW_WAIT_SECONDS", 0.2)
        monkeypatch.setattr(aftersales, "analysis", delayed)
        reads = []

        def trace(c, cursor, sql, params, context, many):
            if getattr(cursor, "name", None) and "vid" in (params or {}):
                reads.append(params["vid"])

        def checkin(dbapi, record):
            if blocked.is_set() and not resume.is_set():
                checked_in.set()

        with observed_requests(sales_pg, trace, checkin, resume) as pool:
            owner = pool.submit(client.get, path + "analysis", params=scope)
            assert blocked.wait(3)
            waiter = pool.submit(client.get, path + "overview", params=scope)
            assert checked_in.wait(2)
            assert sales_pg.pool.checkedout() == 1
            if boundary == "timeout":
                response = waiter.result(timeout=2)
                assert response.status_code == 504
                assert response.json()["error"]["code"] == "QUERY_TIMEOUT"
                assert reads == []
            elif boundary == "publication":
                publish(sales_pg, suffix="3", end=date(2026, 10, 29), rules=rule_parameters())
            resume.set()
            owner_response = owner.result(timeout=5)
            if boundary == "owner_failure":
                assert owner_response.status_code == 503
                assert owner_response.json()["error"]["code"] == "DATABASE_BUSY"
            else:
                assert owner_response.status_code == 200
                assert owner_response.json()["meta"]["data_version"] == scope["data_version"]
            if boundary == "publication":
                response = waiter.result(timeout=5)
                assert response.status_code == 409
                assert response.json()["error"]["code"] == "DATA_VERSION_CHANGED"
            elif boundary in ("owner_failure", "oversize"):
                response = waiter.result(timeout=5)
                assert response.status_code == 200
                assert response.json() == expected
            assert len(reads) == (6 if boundary == "oversize" else 3)


def test_hot_analysis_runs_parallel_and_center_matches_same_default_report(sales_pg, monkeypatch):
    publish(sales_pg, rules=rule_parameters())
    publish(sales_pg, suffix="2", end=date(2026, 10, 28), rules=rule_parameters())
    path = "/api/v1/aftersales/"
    with client_for(sales_pg) as client, ThreadPoolExecutor(2) as pool:
        default = client.get(path + "meta").json()["data"]
        assert client.get(path + "meta", params={"homepage": True}).json()["data"] == default
        scope = {"data_version": default["data_version"], "report_id": default["default_report_id"]}
        center = client.get(path + "overview", params=scope).json()
        page = client.get(path + "overview", params={"data_version": scope["data_version"]}).json()
        selected = client.get(path + "overview", params=dict(scope, detail="summary")).json()
        assert center["meta"] == page["meta"] == selected["meta"] == default
        assert center["data"] == dict(
            page["data"], trend=[p for p in page["data"]["trend"] if p["id"] == scope["report_id"]]
        )
        assert selected["data"] == dict(
            center["data"],
            actions=[],
            category_actions=center["data"]["category_actions"][:3],
            style_actions=center["data"]["style_actions"][:3],
        )

        both, release = Event(), Event()
        original_analysis = aftersales.analysis
        opened = []
        lock = Lock()

        def delayed(repo, q):
            with lock:
                opened.append(q.view)
                if len(opened) == 2:
                    both.set()
            assert release.wait(5)
            return original_analysis(repo, q)

        monkeypatch.setattr(aftersales, "analysis", delayed)
        responses = [
            pool.submit(client.get, path + "analysis", params=dict(scope, view=view))
            for view in ("category", "style")
        ]
        try:
            assert both.wait(2)
        finally:
            release.set()
        assert all(r.result().status_code == 200 for r in responses)


@pytest.mark.parametrize("view", ["mom", "yoy"])
def test_comparison_without_a_bound_report_returns_during_cold_detail_read(
    sales_pg, monkeypatch, view
):
    publish(sales_pg, rules=rule_parameters())
    started, release = Event(), Event()
    actual = aftersales.analysis

    def delayed(repo, q):
        if q.view == "category":
            started.set()
            assert release.wait(6)
        return actual(repo, q)

    monkeypatch.setattr(aftersales, "analysis", delayed)
    with client_for(sales_pg) as client, ThreadPoolExecutor(2) as pool:
        path = "/api/v1/aftersales/analysis"
        owner = pool.submit(client.get, path)
        try:
            assert started.wait(3)
            compare = pool.submit(client.get, path, params={"view": view}).result(timeout=2)
            assert compare.status_code == 200
            assert compare.json()["data"]["total"] == 0
            assert "暂无可对比" in compare.json()["data"]["scope_note"]
        finally:
            release.set()
        assert owner.result().status_code == 200
