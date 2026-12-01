"""来源检查状态仓储：全局会话互斥和短事务，网络调用不占发布事务。"""

from contextlib import contextmanager

import sqlalchemy as sa

from app.modules.data_status.schedule_policy import first_reconciliation, next_reconciliation
from app.modules.data_status.timeliness import (
    direct_day_check,
    merge_daily_arrivals,
    merge_update_timing,
)


def recover_interrupted_checks(c, table, previous, codes, now):
    """调用方已持项目会话锁：遗留checking已无执行者，保留成功证据并从发现时重试。"""
    for code in codes:
        prior = previous.get(code, {})
        if prior.get("check_status") != "checking":
            continue
        values = dict(check_status="failed", checked_at=now, error_code="CHECK_FAILED")
        c.execute(table.update().where(table.c.source_id == code).values(**values))
        previous[code] = {**prior, **values}


def reconciliation_owned_sources(c, codes, now, reconciliation_time):
    """项目锁内判定周路径负责的来源；失败等待期间也不交给普通路径重复接收。"""
    if not codes:
        return set()
    cycles = {
        row["source_id"]: dict(row)
        for row in c.execute(
            sa.text("SELECT * FROM source_reconciliations WHERE source_id = ANY(:codes)"),
            {"codes": list(codes)},
        ).mappings()
    }
    return {
        code
        for code in codes
        if ((cycle := cycles.get(code)) and cycle["status"] in ("running", "failed", "deferred"))
        or now
        >= (
            next_reconciliation(cycle, reconciliation_time)
            if cycle
            else first_reconciliation(now, reconciliation_time)
        )
    }


def read_legacy_tasks(c):
    """读取首轮周对账前冻结的普通任务引用，调用方负责一致事务。"""
    return {
        row["source_id"]: dict(row)
        for row in c.execute(
            sa.text("""
            SELECT r.source_id,t.status,t.queued_at,t.finished_at,t.error_code,t.lease_expires_at
            FROM public.source_reconciliations r
            JOIN public.task_runs t ON t.id=r.legacy_task_id
        """)
        ).mappings()
    }


class CheckpointStore:
    def __init__(self, engine):
        self.engine = engine
        metadata = sa.MetaData()
        self.table = sa.Table("source_checkpoints", metadata, schema="public", autoload_with=engine)
        self.reconciliations = sa.Table(
            "source_reconciliations", metadata, schema="public", autoload_with=engine
        )

    @contextmanager
    def locked(self):
        with self.engine.connect() as c:
            acquired = c.scalar(
                sa.text("SELECT pg_try_advisory_lock(hashtext('project-source-sync'))")
            )
            c.commit()
            try:
                yield c if acquired else None
            finally:
                if c.in_transaction():
                    c.rollback()
                if acquired:
                    c.execute(sa.text("SELECT pg_advisory_unlock(hashtext('project-source-sync'))"))
                    c.commit()

    def read(self, c, table=None):
        if table is None:
            table = self.table
        with c.begin():
            return {r["source_id"]: dict(r) for r in c.execute(sa.select(table)).mappings()}

    def write(self, c, code, *, timing_only=False, **values):
        """持项目锁在同一短事务合并实读时效；独立周对账保留原普通检查状态。"""
        day_check = (
            direct_day_check(values, values["checked_at"])
            if "observed_at" in values and "checked_at" in values
            else None
        )
        if timing_only and not day_check:
            return
        if day_check or "web_updated_at" in values:
            prior = (
                c.execute(
                    sa.select(self.table).where(self.table.c.source_id == code).with_for_update()
                )
                .mappings()
                .first()
            )
            prior = dict(prior) if prior else {}
            snapshot = dict(prior.get("platform_snapshot", {}))
            if day_check:
                snapshot["daily_arrivals"] = merge_daily_arrivals(
                    snapshot.get("daily_arrivals", {}), day_check
                )
            if timing_only and prior:
                c.execute(
                    self.table.update()
                    .where(self.table.c.source_id == code)
                    .values(platform_snapshot=snapshot)
                )
                return
            if "web_updated_at" in values:
                checked = values["web_checked_at"]
                if prior.get("web_checked_at") and checked < prior["web_checked_at"]:
                    raise ValueError("WEB_CHECK_OLDER_OR_SOURCE_UNINITIALIZED")
                snapshot["update_timing"] = merge_update_timing(
                    prior, values["web_updated_at"], checked
                )
            values["platform_snapshot"] = snapshot
        self.upsert(c, self.table, code, **values)

    def write_reconciliation(self, c, code, **values):
        self.upsert(c, self.reconciliations, code, **values)

    def write_pending_daily_receipt(self, c, code, day):
        """在接收结算事务内记住实查业务日，跨周对账和跨零点都保留。"""
        snapshot = self.table.c.platform_snapshot
        value = (
            snapshot.op("||")(sa.cast({"pending_daily_receipt": day.isoformat()}, snapshot.type))
            if day
            else snapshot.op("-")("pending_daily_receipt")
        )
        c.execute(
            self.table.update()
            .where(self.table.c.source_id == code)
            .values(platform_snapshot=value)
        )

    @staticmethod
    def upsert(c, table, code, **values):
        """调用方持会话锁及短事务；需要时与同源接受状态原子结算。"""
        result = c.execute(table.update().where(table.c.source_id == code).values(**values))
        if not result.rowcount:
            c.execute(table.insert().values(source_id=code, **values))
