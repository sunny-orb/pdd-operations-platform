"""运营中心商品卡的真实读取范围、目录复用与当前快照核验。"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event, Lock

import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.api import product_board
from app.api.product_board_schemas import CatalogData, PageData, ScoresData
from app.core.config import Settings
from app.main import create_app
from app.modules.product_board.query import BoardQuery, catalog, days, score_cards
from app.modules.product_board.repository import Repository, snapshot, wire
from app.modules.product_board.source import normalize
from app.modules.product_board.storage import ProductBoardStore
from tests.test_product_board_storage import candidate

pytest_plugins = ["tests.sales_pg_support"]


def test_homepage_card_reads_each_directory_once_with_exact_data_and_new_version(
    sales_pg, tmp_path, monkeypatch
):
    end, rows = candidate(duplicate_profile=False)
    rows["profile_records"] = normalize(
        "profile_records",
        [
            dict(__id=1, spigf="123", spmc="经营款", cpdj="新品"),
            dict(__id=2, spigf="456", spmc="仅有资料", cpdj="新品"),
        ],
        end,
    )
    store = ProductBoardStore(sales_pg, tmp_path)
    store.run(lambda hb: (end, rows))
    with snapshot(sales_pg) as repo:
        version = repo.token
        main = BoardQuery(max(repo.start, repo.end - timedelta(days=30)), repo.end)
        score = BoardQuery(repo.start, repo.end, level="新品", size=12)
        expected = [
            (CatalogData, catalog(repo, main)),
            (PageData, days(repo, main)),
            (ScoresData, score_cards(repo, score)),
            (CatalogData, catalog(repo, score, True)),
        ]
        expected = [
            model.model_validate(wire(result)).model_dump(mode="json") for model, result in expected
        ]
    assert len(expected[0]["items"]) == 1
    assert len(expected[3]["items"]) == 2
    reads = Counter()
    old_read = Repository.identity_rows

    def record(repo, start, end):
        reads[(start, end)] += 1
        return old_read(repo, start, end)

    monkeypatch.setattr(Repository, "identity_rows", record)
    requests = [
        ("catalog", main, dict(scope="main")),
        ("days", main, {}),
        ("scores", score, dict(level="新品", page_size="12")),
        ("catalog", score, dict(scope="score")),
    ]
    with TestClient(create_app(Settings(_env_file=None, database_url=""))) as client:
        client.app.state.engine = sales_pg

        def read(item):
            path, q, extra = item
            return client.get(
                "/api/v1/products/" + path,
                params=dict(date_from=q.start, date_to=q.end, data_version=version, **extra),
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(read, requests))
        assert [r.status_code for r in results] == [200] * len(requests)
        assert [r.json()["data"] for r in results] == expected
        assert reads == {(main.start, main.end): 1, (score.start, score.end): 1}
        assert read(("days", main, dict(page=2))).json()["data"]["items"] == []
        assert read(("scores", score, dict(category="无此品类"))).json()["data"]["total"] == 0
        assert reads == {(main.start, main.end): 1, (score.start, score.end): 1}
        store.run(lambda hb: candidate(amount="47.25"))
        assert [read(item).status_code for item in requests] == [409] * len(requests)


def test_directory_waiters_release_connections_and_recheck_version_after_build(
    sales_pg, tmp_path, monkeypatch
):
    store = ProductBoardStore(sales_pg, tmp_path)
    store.run(lambda hb: candidate())
    engine = sa.create_engine(sales_pg.url, pool_size=2, max_overflow=0, pool_timeout=0.3)
    building, waiting, release = Event(), Event(), Event()
    build = product_board.listing_directory

    def hold_build(*args):
        building.set()
        assert release.wait(10)
        return build(*args)

    monkeypatch.setattr(product_board, "listing_directory", hold_build)
    app = create_app(Settings(_env_file=None, database_url=""))
    cache = app.state.product_directory_cache
    get_or_compute = cache.get_or_compute
    count = 0
    lock = Lock()

    def record_arrivals(*args):
        nonlocal count
        with lock:
            count += 1
            if count == 3:
                waiting.set()
        return get_or_compute(*args)

    monkeypatch.setattr(cache, "get_or_compute", record_arrivals)
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=3) as pool:
        app.state.engine = engine
        with snapshot(sales_pg) as repo:
            params = dict(
                date_from=repo.end - timedelta(days=30), date_to=repo.end, data_version=repo.token
            )
        first = pool.submit(client.get, "/api/v1/products/catalog", params=params)
        try:
            assert building.wait(3)
            others = [
                pool.submit(client.get, "/api/v1/products/days", params=params) for _ in range(2)
            ]
            assert waiting.wait(3)
            assert engine.pool.checkedout() == 1
            assert client.get("/api/v1/products/meta").status_code == 200
            store.run(lambda hb: candidate(amount="47.25"))
        finally:
            release.set()
        assert [req.result().status_code for req in [first, *others]] == [409, 409, 409]
        fresh = client.get("/api/v1/products/meta").json()["data"]["data_version"]
        response = client.get("/api/v1/products/days", params={**params, "data_version": fresh})
        assert response.status_code == 200
        assert response.json()["data"]["items"][0]["revenue"] == "47.25"
