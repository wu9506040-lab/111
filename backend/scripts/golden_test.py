"""T05 golden test：固定数据集 + 冻结协议 + 同种子（20261202）重跑，误差必须为 0。

权威源：技术架构方案 §11.1 #9、§12.3 复算；架构与编码约定 §3.6。
SDD 追溯：SDD-T05-VERIFY-A1。

设计纪律：
- 数据来自 poC 34 列 CSV 的确定性采样（random.Random(20261202)），不使用墙钟时间。
- 冻结协议把数据指纹、采样指纹、as_of、horizons、插件集合、排除字段全部登记，
  协议本身也计算 SHA-256（protocol_id）。
- 编排器的 `run_id` 是 uuid4 生成的任务标识，不是预测语义，canonical 时排除；
  其余语义字段（点、区间、路由、回测、协调、三态、证据等级）逐字节参与指纹。
- 同一次进程连跑两次，指纹必须相等且等于冻结指纹，误差定义为 0；否则退出码 1。

用法：
    python backend/scripts/golden_test.py            # 校验（默认）
    python backend/scripts/golden_test.py --record  # 首次取证：打印待回填的冻结指纹
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.app.core.routing.router import ROUTING_RULE_VERSION  # noqa: E402
from backend.app.plugins.models.base import Observation, Series  # noqa: E402
from backend.app.services.forecast_orchestrator import (  # noqa: E402
    ForecastOrchestrator,
    ForecastRequest,
)
from backend.scripts.import_demo_csv import compute_sha256, load_rows  # noqa: E402

UTC = timezone.utc
GOLDEN_SEED = 20261202
SAMPLE_SIZE = 420  # >= 400，区间有证据（n<400 时全 None，不适合做指纹主样本）
HORIZONS = (1, 2, 4, 8)
AS_OF_OFFSET_DAYS = 30
PROTOCOL_VERSION = "golden-v1.0"
EXCLUDED_FIELDS = ("run_id",)
FROZEN_AT = "2026-12-02T00:00:00Z"  # 协议冻结时刻，固定值，禁止墙钟

# 由 `python backend/scripts/golden_test.py --record` 取证后回填；空串表示尚未回填。
EXPECTED_PROTOCOL_ID = "ede224753270ef3cfccc45383f4c42c5ee90e755c4843f6a3869d130927235da"
# 2026-12-03 重录：detail 新增 model_version/snapshot_id/frozen_at 三键（解释注入所需），
# 数据集/协议未变，非数据漂移；snapshot_id 按输入内容派生故重跑误差仍为 0。
EXPECTED_FINGERPRINT = "31ebd18e7af63ee70a251acbd0b85fecded3b168823b1d30273143280d691073"


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _default(value: object) -> object:
    """numpy 标量 / datetime 的 JSON 兼容转换；不吞掉未知类型。"""
    if isinstance(value, datetime):
        return value.isoformat()
    item = getattr(value, "item", None)
    if callable(item):
        return item()
    raise TypeError(f"golden canonical JSON 不支持类型：{type(value)!r}")


def canonical_bytes(payload: object) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=_default,
    ).encode("utf-8")


def _dominant_sku(rows: list[Any]) -> str:
    counts: Counter[str] = Counter(row.product_id for row in rows)
    return min(counts.items(), key=lambda item: (-item[1], item[0]))[0]


def _to_datetime(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC)


def build_sample(rows: list[Any]) -> tuple[Series, datetime, str]:
    """确定性采样：选行数最多的 SKU，按种子抽 SAMPLE_SIZE 行，按时间排序。"""
    sku = _dominant_sku(rows)
    candidates = sorted(
        (row for row in rows if row.product_id == sku),
        key=lambda row: (row.occurred_at, row.row_no),
    )
    count = min(SAMPLE_SIZE, len(candidates))
    indices = sorted(random.Random(GOLDEN_SEED).sample(range(len(candidates)), count))
    sampled = [candidates[index] for index in indices]

    sample_payload = [
        {
            "row_no": row.row_no,
            "occurred_at": row.occurred_at.isoformat(),
            "known_at": row.known_at.isoformat(),
            "value": float(row.sale_amount),
            "is_stockout": int(row.is_stockout),
        }
        for row in sampled
    ]
    sample_fp = _sha256(canonical_bytes(sample_payload))

    observations = tuple(
        Observation(
            occurred_at=_to_datetime(row.occurred_at),
            value=float(row.sale_amount),
            known_at=_to_datetime(row.known_at),
            business_known_at=(
                _to_datetime(row.business_known_at) if row.business_known_at is not None else None
            ),
            exogenous={
                "price": float(row.actual_price or row.list_price or 1.0),
                "is_promo": float(row.is_promo),
                "is_stockout": float(row.is_stockout),
                "discount": float(row.discount),
            },
        )
        for row in sampled
    )
    known_times: list[datetime] = []
    for obs in observations:
        if obs.known_at is not None:
            known_times.append(obs.known_at)
    as_of = max(known_times) + timedelta(days=AS_OF_OFFSET_DAYS)
    return Series(series_id=sku, observations=observations, level="base"), as_of, sample_fp


def build_protocol(
    data_sha256: str, sample_fp: str, as_of: datetime, sample_size: int
) -> dict[str, object]:
    """冻结协议：任何一项变化都必须生成新的 golden 指纹。"""
    return {
        "protocol_version": PROTOCOL_VERSION,
        "seed": GOLDEN_SEED,
        "csv_file": "PoC演示数据-真实底座加模拟补丁.csv",
        "data_sha256": data_sha256,
        "sample_size": sample_size,
        "sample_fingerprint": sample_fp,
        "sample_method": "dominant-SKU + Random(seed).sample + sort_by(occurred_at,row_no)",
        "as_of": as_of.isoformat(),
        "horizons": list(HORIZONS),
        "plugins": ["naive", "statsforecast", "lightgbm"],
        "lightgbm_seed": GOLDEN_SEED,
        "lightgbm_num_threads": 1,
        "routing_rule_version": ROUTING_RULE_VERSION,
        "cleaning_rule_version": "1.0.0",
        "frozen_at": FROZEN_AT,
        "canonical_excluded_fields": list(EXCLUDED_FIELDS),
    }


def run_once() -> dict[str, object]:
    """完整执行一次 golden：返回协议 ID、指纹、语义摘要。"""
    csv_path = _PROJECT_ROOT / "poC数据" / "PoC演示数据-真实底座加模拟补丁.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"golden 固定数据集不存在：{csv_path}")
    columns, rows = load_rows(csv_path)
    if len(columns) != 34:
        raise ValueError(f"golden 固定数据集列数异常：{len(columns)}")

    series, as_of, sample_fp = build_sample(rows)
    protocol = build_protocol(compute_sha256(csv_path), sample_fp, as_of, len(series.observations))
    protocol_id = _sha256(canonical_bytes(protocol))

    result = ForecastOrchestrator().run(
        ForecastRequest(as_of=as_of, horizons=HORIZONS, series=(series,))
    )
    detail = result.as_dict()
    for field in EXCLUDED_FIELDS:
        detail.pop(field, None)

    fingerprint = _sha256(canonical_bytes({"protocol_id": protocol_id, "result": detail}))
    return {
        "protocol_id": protocol_id,
        "fingerprint": fingerprint,
        "rows": len(series.observations),
        "series_id": series.series_id,
        "as_of": as_of.isoformat(),
        "verdict": result.verdict,
        "evidence_grade": result.evidence_grade,
        "data_sha256": protocol["data_sha256"],
        "detail": detail,
    }


def explanation_injection_readiness(detail_data: dict[str, object]) -> dict[str, object]:
    """取证：T03 detail.data 是否携带解释冻结三键。缺任一即不可自动注入。"""
    required = ("model_version", "snapshot_id", "frozen_at")
    missing = [key for key in required if key not in detail_data]
    return {
        "injectable": not missing,
        "missing": missing,
        "note": (
            "三键齐全才允许注入 data['explanation']；缺失时前端诚实占位层是正确 fail-closed，"
            "禁止硬凑参数或伪造冻结信息。"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="T05 golden test（冻结协议重跑误差为 0）")
    parser.add_argument("--record", action="store_true", help="打印待回填的冻结指纹")
    args = parser.parse_args()

    first = run_once()
    second = run_once()

    print("[golden] 数据集 SHA-256:", first["data_sha256"])
    print("[golden] 协议 ID:", first["protocol_id"])
    print("[golden] 采样行数:", first["rows"], "SKU:", first["series_id"])
    print("[golden] as_of:", first["as_of"], "verdict:", first["verdict"])
    print("[golden] 证据等级:", first["evidence_grade"])
    print("[golden] 首次指纹:", first["fingerprint"])
    print("[golden] 重跑指纹:", second["fingerprint"])

    repeat_error = 0 if first["fingerprint"] == second["fingerprint"] else 1
    print("[golden] 重跑误差:", repeat_error)

    detail = first["detail"]
    readiness = explanation_injection_readiness(
        detail if isinstance(detail, dict) else {}
    )
    print("[explanation] 自动注入可行性:", readiness)

    if args.record:
        print("[record] EXPECTED_PROTOCOL_ID =", repr(first["protocol_id"]))
        print("[record] EXPECTED_FINGERPRINT =", repr(first["fingerprint"]))
        return 0 if repeat_error == 0 else 1

    if not EXPECTED_FINGERPRINT:
        print("[golden] 冻结指纹尚未回填：请先用 --record 取证并写入常量")
        return 1
    if first["protocol_id"] != EXPECTED_PROTOCOL_ID:
        print("[golden] 不通过：协议 ID 与冻结值不一致")
        return 1
    if repeat_error != 0 or first["fingerprint"] != EXPECTED_FINGERPRINT:
        print("[golden] 不通过：重跑指纹与冻结指纹不一致")
        return 1
    print("[golden] 通过：重跑误差 = 0，指纹与冻结值一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
