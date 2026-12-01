"""从固定RR四输入生成当期60日试行标准和评分，不接上游或写库。"""

import hashlib
import json
from datetime import timedelta
from pathlib import Path

from app.db import listing_facts

from .features import observations
from .model import FEATURES, build_calibration, score_observation
from .rules import parameters

METRIC_CODES = dict(
    zip(
        FEATURES,
        (
            "visitors_7d",
            "product_revenue_7d",
            "units_7d",
            "favorites_7d",
            "score_conversion_rate_7d",
            "revenue_per_visitor_7d",
            "ad_roi_7d",
            "ad_click_through_rate_7d",
            "ad_click_conversion_rate_7d",
            "revenue_multiple_7d",
        ),
        strict=True,
    )
)


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")
        ).encode()
    ).hexdigest()


def producer_hash():
    sources = {
        name: Path(__file__).with_name(name).read_text()
        for name in ("model.py", "features.py", "service.py", "rules.py", "publisher.py")
    }
    sources["db/listing_facts.py"] = Path(listing_facts.__file__).read_text()
    return digest(sources)


def _score_rows(repo, code, start, end):
    """在评分快照内按原顺序读取当期事实，仅传输双七日特征所需的指标和去重键。"""
    if code == "product_daily":
        table, day = "read_product_daily_facts", "business_date"
        identity_fields = ("listing_id", "source_shop_id", "source_product_id")
        measures = ("visitors", "product_revenue", "units", "orders", "favorites", "buyers")
    else:
        table, day = "read_product_promotion_records", "period_start"
        identity_fields = ("listing_id",)
        measures = (
            "source_row_key",
            "impressions",
            "clicks",
            "spend",
            "attributed_revenue",
            "attributed_deals",
        )
    return listing_facts.grouped_listing_facts(
        repo.c,
        table=table,
        day=day,
        day_key=day,
        measures=measures,
        identity_fields=identity_fields,
        order=f"{day},source_shop_id,source_product_id,source_row_key",
        where=f"dataset_version_id=:version AND {day} BETWEEN :start AND :end",
        params=dict(version=repo.params[code], start=start, end=end),
    )


def build_bundle(repo):
    """输入固定且相容的四版本Repository，输出全量新品及独立标准；不读取去年训练。"""
    start, end = repo.end - timedelta(days=59), repo.end
    profiles = repo.profiles()
    rows = observations(
        _score_rows(repo, "product_daily", start, end),
        _score_rows(repo, "product_promotion", start, end),
        profiles,
        [(start, end)],
    )
    calibration = build_calibration(
        rows, as_of_date=end, authorized_ranges=[(start, end)], favorites_additive=True
    )
    current = sorted(
        (r for r in rows if r["window_end"] == end and r["level"] == "新品"),
        key=lambda r: r["listing_id"],
    )
    scores = [
        dict(
            score_observation(row, calibration),
            listing_id=row["listing_id"],
            raw_features=row["raw_features"],
            category=row["category"],
        )
        for row in current
    ]
    return dict(
        inputs={
            code: repo.params[code]
            for code in ("product_daily", "product_promotion", "profile_records", "profile_links")
        },
        start=start,
        end=end,
        calibration=calibration,
        scores=scores,
        parameters=parameters(),
        producer=producer_hash(),
    )


def publication_edges(inputs, start, end, standard):
    """评分发布、复用与展示共用同一组输入版本、训练区间和观察区间。"""
    return dict(
        score_standards=[
            ("product_history", inputs["product_daily"], start, end - timedelta(days=14)),
            ("ad_current", inputs["product_promotion"], start, end - timedelta(days=14)),
            ("profile", inputs["profile_links"], None, None),
        ],
        product_scores=[
            ("product_current", inputs["product_daily"], end - timedelta(days=6), end),
            (
                "product_previous",
                inputs["product_daily"],
                end - timedelta(days=13),
                end - timedelta(days=7),
            ),
            ("ad_current", inputs["product_promotion"], end - timedelta(days=6), end),
            ("profile", inputs["profile_links"], None, None),
            ("standard", standard, None, None),
        ],
    )


def validate_bundle(bundle):
    """封版前校验完整K/十项/权重/候选门控；失败不得推进当前入口。"""
    if bundle["parameters"] != parameters():
        raise ValueError("SCORING_RULE_PACKAGE_INVALID")
    seen = set()
    for row in bundle["scores"]:
        key = (row["platform_code"], row["shop_id"], row["product_id"])
        if key in seen or set(row["signals"]) != set(FEATURES):
            raise ValueError("SCORE_IDENTITY_OR_SIGNALS_INVALID")
        seen.add(key)
        if (
            row["pending_weight"] < 14
            or row["complete_score"] is not None
            or row["formal_scaling_eligible"]
        ):
            raise ValueError("TRIAL_GATES_BYPASSED")
        if sum(r["weight"] for r in row["signals"].values()) != 100:
            raise ValueError("SCORE_WEIGHTS_INVALID")
