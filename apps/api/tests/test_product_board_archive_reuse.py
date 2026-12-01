"""自然接收按固定版本复用保留的原输入，真实 PostgreSQL 观察公网读取形状。"""

import json
from collections import Counter
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.modules import archive_payload
from app.modules.product_board import incremental
from app.modules.product_board.storage import ProductBoardStore
from tests.test_product_board_incremental import Source, heads, receive
from tests.test_product_board_legacy_baseline import reseal_fixture

pytest_plugins = ["tests.sales_pg_support"]


def source_archive(engine, version):
    with engine.connect() as c:
        return Path(
            c.scalar(
                sa.text("SELECT retained_input_ref FROM dataset_versions WHERE id=:v"),
                {"v": version},
            )
        )


@contextmanager
def old_fact_reads(engine, versions):
    reads = []
    tables = (
        "read_product_daily_facts",
        "read_product_promotion_records",
        "profile_source_records",
    )

    def capture(connection, cursor, statement, parameters, context, many):
        if not cursor.description or not isinstance(parameters, dict):
            return
        fields = [col.name for col in cursor.description]
        if "source_row_key" not in fields or not any(name in statement for name in tables):
            return
        if any(value in versions for value in parameters.values() if isinstance(value, str)):
            reads.append((len(fields), cursor.rowcount))

    sa.event.listen(engine, "after_cursor_execute", capture)
    try:
        yield reads
    finally:
        sa.event.remove(engine, "after_cursor_execute", capture)


@pytest.mark.parametrize(
    "selected", ["product_daily", "product_promotion", "profile_records", "rebuild"]
)
def test_pinned_source_archives_serve_partial_reception_and_rebuild(sales_pg, tmp_path, selected):
    source = Source(date(2026, 11, 12))
    store = ProductBoardStore(sales_pg, tmp_path)
    first = receive(store, source)
    source.raw["product_daily"][0]["transaction_amount"] = "31.200"
    before = receive(store, source, ("product_daily",))
    assert first["versions"]["product_daily"] != before["versions"]["product_daily"]
    source.raw["product_daily"][0]["transaction_amount"] = "39.20"
    source.raw["product_promotion"][0]["total_cost"] = "8.4700"
    source.raw["profile_records"][0]["spigf"] = "123\n456"
    source.calls.clear()
    with old_fact_reads(sales_pg, set(before["versions"].values())) as reads:
        if selected == "rebuild":
            after = store.rebuild_profiles()
        else:
            after = receive(store, source, (selected,))
            assert [code for code, periods in source.calls] == [selected]
            assert before["versions"][selected] != after["versions"][selected]
            assert store.changes == [
                dict(
                    dataset=selected,
                    previous_version=before["versions"][selected],
                    removed_keys=0,
                    identity_changes=0,
                )
            ]
        assert after["rows"] == before["rows"]
        for code in source.raw.keys() - {selected}:
            assert after["versions"][code] == before["versions"][code]
        assert heads(sales_pg) == after["versions"]
        assert reads == []
    repeated = (
        store.rebuild_profiles() if selected == "rebuild" else receive(store, source, (selected,))
    )
    assert repeated["versions"] == after["versions"]


def test_full_reconciliation_counts_archive_keys_and_preserves_unconfirmed_head(sales_pg, tmp_path):
    source = Source(date(2026, 11, 12))
    store = ProductBoardStore(sales_pg, tmp_path)
    before = receive(store, source)["versions"]
    source.raw["product_promotion"].pop(0)
    source.raw["product_promotion"][0]["spu_id"] = "456"
    with pytest.raises(ValueError, match="SOURCE_DELETE_UNCONFIRMED"):
        receive(store, source, ("product_promotion",))
    assert heads(sales_pg) == before
    with old_fact_reads(sales_pg, set(before.values())) as reads:
        after = receive(store, source, ("product_promotion",), full_sources=("product_promotion",))
        assert not reads
    assert store.changes == [
        dict(
            dataset="product_promotion",
            previous_version=before["product_promotion"],
            removed_keys=1,
            identity_changes=1,
        )
    ]
    with sales_pg.connect() as c:
        records = sa.text(
            "SELECT source_product_id FROM read_product_promotion_records "
            "WHERE dataset_version_id=:v AND period_start='2026-11-11'"
        )
        assert c.scalar(records, {"v": before["product_promotion"]}) == "123"
        assert c.scalar(records, {"v": after["versions"]["product_promotion"]}) == "456"


def test_reused_archive_with_wrong_version_content_rejected_before_receiving(sales_pg, tmp_path):
    source = Source(date(2026, 11, 12))
    store = ProductBoardStore(sales_pg, tmp_path)
    before = receive(store, source)["versions"]
    archive = source_archive(sales_pg, before["product_daily"])
    path = archive / "product_daily.json"
    raw = json.loads(path.read_text())
    raw[0]["product_revenue"] = "15.90"
    reseal_fixture(archive, path.name, json.dumps(raw))
    source.calls.clear()
    with pytest.raises(ValueError, match="INCREMENTAL_BASELINE_MISMATCH"):
        receive(store, source, ("profile_records",))
    assert source.calls == []
    assert heads(sales_pg) == before


def test_shared_compressed_archive_is_checked_once_per_reception_checkpoint(
    sales_pg, tmp_path, monkeypatch
):
    (tmp_path / "config").mkdir()
    (tmp_path / "config/archive.toml").write_text("payload_dedup_enabled=true\nmin_free_bytes=0\n")
    source = Source(date(2026, 11, 12))
    store = ProductBoardStore(sales_pg, tmp_path / "ingestion" / "products")
    first = receive(store, source)["versions"]
    archive = source_archive(sales_pg, first["product_daily"])
    chunks = archive_payload.read_manifest(archive / "product_daily.json")["chunks"]
    copies = Counter(chunk["sha256"] for chunk in chunks)
    reads = Counter()
    read_block = archive_payload.read_block

    def observe(root, item):
        if item["sha256"] in copies:
            reads[item["sha256"]] += 1
        return read_block(root, item)

    monkeypatch.setattr(archive_payload, "read_block", observe)
    assert receive(store, source, ("profile_records",))["versions"] == first
    # 读入时校完整目录、还原商品原行、成功前复验。四个头共用此目录。
    assert all(0 < reads[digest] <= 3 * count for digest, count in copies.items())


def test_archive_decode_renews_by_elapsed_time_while_processing_large_inputs(
    sales_pg, tmp_path, monkeypatch
):
    source = Source(date(2026, 11, 12))
    source.raw["profile_records"] = [{"__id": str(index)} for index in range(3001)]
    store = ProductBoardStore(sales_pg, tmp_path)
    version_id = receive(store, source)["versions"]["profile_records"]
    with sales_pg.connect() as c:
        version = (
            c.execute(sa.text("SELECT * FROM dataset_versions WHERE id=:v"), {"v": version_id})
            .mappings()
            .one()
        )
    checkpoints = iter((0, 2, 31, 33))
    elapsed = 0

    def clock():
        nonlocal elapsed
        elapsed = next(checkpoints)
        return elapsed

    renewals = []
    monkeypatch.setattr(incremental, "monotonic", clock, raising=False)
    _, rows = incremental.restore_baseline(
        store, "profile_records", version, lambda: renewals.append(elapsed)
    )
    assert len(rows) == 3001
    assert renewals == [0, 31]
