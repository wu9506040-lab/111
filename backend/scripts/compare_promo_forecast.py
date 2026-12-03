"""促销预测对比：真实 CSV 取满 770 天，跑「无促销 vs 有促销」两次预测。

真跑命令：python backend/scripts/compare_promo_forecast.py

数据性质：公开数据底座 + 模拟补丁（sale_amount/discount/is_promo 等为模拟字段），
非真实客户数据；所有画像 / 预测 evidence_grade=模拟。数字来自真实编排器运行，
脚本不加工、不伪造；若两轮一致则如实说明原因。
"""

from __future__ import annotations

import csv
import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.app.plugins.models.base import Observation, Series  # noqa: E402
from backend.app.plugins.models.lightgbm_plugin import LightGBMPlugin  # noqa: E402
from backend.app.plugins.models.naive_plugin import NaivePlugin  # noqa: E402
from backend.app.services.forecast_orchestrator import (  # noqa: E402
    ForecastOrchestrator,
    ForecastRequest,
    ForecastResult,
)

UTC = timezone.utc
CSV_PATH = ROOT / "poC数据" / "PoC演示数据-真实底座加模拟补丁.csv"
EXO_FIELDS = (
    "discount",
    "is_promo",
    "is_stockout",
    "holiday_flag",
    "activity_flag",
    "precpt",
    "avg_temperature",
    "avg_humidity",
    "avg_wind_level",
)
PROMO_PLAN: tuple[Mapping[str, float], ...] = (
    {"discount": 0.8, "is_promo": 1.0},
    {"discount": 1.0, "is_promo": 0.0},
    {"discount": 0.9, "is_promo": 1.0},
    {"discount": 1.0, "is_promo": 0.0},
)
HORIZONS = (4,)


def load_daily_series(csv_path: Path) -> tuple[Series, datetime]:
    """全群按日聚合：value=日销售额之和，known_at=当日最晚可知日（保守截断）。"""
    grouped: dict[str, dict[str, Any]] = {}
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            day = str(row["occurred_at"])
            bucket = grouped.setdefault(
                day,
                {"value": 0.0, "known": None, "exo": {key: [] for key in EXO_FIELDS}},
            )
            bucket["value"] += float(row["sale_amount"])
            known = datetime.fromisoformat(str(row["known_at"])).replace(tzinfo=UTC)
            if bucket["known"] is None or known > bucket["known"]:
                bucket["known"] = known
            for key in EXO_FIELDS:
                bucket["exo"][key].append(float(row[key]))

    observations = tuple(
        Observation(
            occurred_at=datetime.fromisoformat(day).replace(tzinfo=UTC),
            value=bucket["value"],
            known_at=bucket["known"],
            exogenous={
                key: sum(values) / max(len(values), 1)
                for key, values in bucket["exo"].items()
            },
        )
        for day, bucket in sorted(grouped.items())
    )
    as_of = max(obs.known_at for obs in observations if obs.known_at is not None)
    series = Series(series_id="ALL-PRODUCTS", observations=observations, level="agg")
    return series, as_of


def show(label: str, result: ForecastResult) -> None:
    """打印一次运行的诚实产物：verdict / 选中模型 / 点 / 区间 / 回测证据。"""
    selected = result.routes[0]["selected_model"] if result.routes else "?"
    point = result.points[0] if result.points else {}
    interval = result.intervals[0] if result.intervals else {}
    wapes = result.backtests.get("wape_by_plugin", {})
    print(f"--- {label} ---")
    print(f"  总判定 verdict      : {result.verdict}")
    print(f"  画像 verdict        : {[p['verdict'] for p in result.profiles]}")
    print(f"  选中模型 / 基线     : {selected} / naive")
    print(
        f"  点预测 point        : {point.get('point')} "
        f"(P10={point.get('p10')}, P50={point.get('p50')}, P90={point.get('p90')})"
    )
    print(
        f"  区间 verdict/coverage: {interval.get('verdict')} / {interval.get('coverage')} "
        f"(n={interval.get('sample_size')}, P10={interval.get('p10')}, P90={interval.get('p90')})"
    )
    print(
        "  回测 WAPE           : "
        + ", ".join(f"{name}={value:.4f}" for name, value in sorted(wapes.items()))
        + f" / 原点数={result.backtests.get('origin_count')}"
    )
    print(f"  降级事件            : {list(result.degradation_events)}")
    print(f"  结果内 future_exo   : {result.as_dict()['future_exogenous']}")


def compare(label: str, no_promo: ForecastResult, with_promo: ForecastResult) -> None:
    """如实对比两轮点预测；相同就说相同，并给出可核验的原因。"""
    a = no_promo.points[0]["point"] if no_promo.points else None
    b = with_promo.points[0]["point"] if with_promo.points else None
    selected = no_promo.routes[0]["selected_model"] if no_promo.routes else "?"
    print(f"=== {label}：促销影响 ===")
    if a is None or b is None:
        print("  点预测缺失（证据不足），无法比较促销影响；不输出任何数字。")
        return
    print(f"  无促销 point = {a:.4f}；有促销 point = {b:.4f}")
    if a:
        print(f"  差值 Δ = {b - a:+.4f}（{(b - a) / a * 100:+.2f}%）")
    else:
        print("  基准为 0，无法算百分比")
    if abs(b - a) < 1e-12:
        if selected != "lightgbm":
            reason = (
                f"默认路由选中 {selected}，该模型不消费 future_exogenous；"
                "促销计划只传给真实消费外生的 LightGBM 链路"
            )
        elif any(event.get("fallback") for event in no_promo.degradation_events):
            reason = "LightGBM 降级到 Naive，未使用外生特征"
        else:
            reason = "模型已用外生特征，但训练数据中促销与销量的关联不足，预测未变化"
        print(f"  促销未改变预测。原因：{reason}")
    else:
        direction = "上调" if b > a else "下调"
        print(f"  促销{direction}了预测；差异来自 LightGBM 消费 future_exogenous 后的真实输出。")


def main() -> None:
    series, as_of = load_daily_series(CSV_PATH)
    print("=== 促销预测对比（真跑 ForecastOrchestrator.run）===")
    print("数据性质：公开数据底座 + 模拟补丁（非真实客户）；evidence_grade=模拟")
    print(
        f"样本：{len(series.observations)} 天 / "
        f"{len({o.occurred_at.strftime('%G-W%V') for o in series.observations})} 周 / "
        f"101 个 product 全群按日聚合；as_of={as_of.date()}（最后可知日）"
    )
    print(f"horizons={HORIZONS}；促销计划={list(PROMO_PLAN)}")
    print()

    configs = (
        ("默认路由", ForecastOrchestrator()),
        (
            "强制LightGBM",
            ForecastOrchestrator(plugins={"naive": NaivePlugin(), "lightgbm": LightGBMPlugin()}),
        ),
    )
    for label, orchestrator in configs:
        no_promo = orchestrator.run(
            ForecastRequest(
                as_of=as_of,
                horizons=HORIZONS,
                series=(series,),
                future_exogenous=(),
            )
        )
        with_promo = orchestrator.run(
            ForecastRequest(
                as_of=as_of,
                horizons=HORIZONS,
                series=(series,),
                future_exogenous=PROMO_PLAN,
            )
        )
        show(f"{label} / A 无促销", no_promo)
        show(f"{label} / B 有促销", with_promo)
        compare(label, no_promo, with_promo)
        print()


if __name__ == "__main__":
    main()
