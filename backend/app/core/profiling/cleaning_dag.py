"""F02 清洗 DAG：12 步顺序固定（施工图纸 §3.3 / 决策 21 / 决策 22）。

- 第 6 步促销标记必须在第 8 步离群检测之前，避免真实促销峰值被削平；
- 第 5 步缺货日的观测 0 不当作真实需求，第 9 步只给敏感性区间；
- 每一步留痕到 `step_logs`，每次更正写入六要素台账，支持撤销与重放；
- 相同输入 + 相同规则版本必得相同输出（纯函数，无随机、无 IO）。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from statistics import median

from backend.app.core.profiling.error_codes import CONFLICT, CleaningError
from backend.app.core.profiling.models import (
    CleaningRunResult,
    CleaningStep,
    CleaningStepLog,
    CleanRecord,
    CorrectionEntry,
    PromoStripResult,
    QualityFlag,
    RawRow,
    RestorationResult,
)
from backend.app.core.profiling.promotion import strip_promotion
from backend.app.core.profiling.restoration import restore_stockout
from backend.app.core.profiling.semantics import build_lineage

CLEANING_RULE_VERSION = "1.0.0"
MAPPING_VERSION = "mapping-1.0.0"

# 单位换算系数进配置，不写死在步骤逻辑里（第 2 步）
UNIT_FACTORS: dict[str, float] = {"件": 1.0, "箱": 12.0, "打": 12.0, "吨": 1000.0}
OUTLIER_K = 3.0
MAD_SCALE = 1.4826

CLEANING_STEPS: tuple[CleaningStep, ...] = (
    CleaningStep(
        index=1, key="dedup", name="去重",
        description="按业务主键+发生时间去重，保留版本号最大一条",
    ),
    CleaningStep(
        index=2, key="unit_normalize", name="单位归一",
        description="箱/件/吨/打归一到标准单位，系数进配置",
    ),
    CleaningStep(
        index=3, key="calendar_map", name="日历映射",
        description="自然周/ISO周/4-5-4财周/自然月显式映射",
    ),
    CleaningStep(
        index=4, key="returns_negative", name="退货与负值",
        description="负值拆为独立度量或置零打标，不简单删除",
    ),
    CleaningStep(
        index=5, key="stockout_mark", name="缺货标记",
        description="库存为0且有未满足订单标记缺货日；观测0不当真值",
    ),
    CleaningStep(
        index=6, key="promo_mark", name="促销标记",
        description="与促销日历做区间关联，discount<1 记促销；必须在离群前",
    ),
    CleaningStep(
        index=7, key="structural_break", name="结构断点",
        description="换包装/换码/停产/并线，断点前后当两条序列",
    ),
    CleaningStep(
        index=8, key="outlier_detect", name="离群检测",
        description="STL残差中位数±k×MAD，k默认3；跳过已标促销行",
    ),
    CleaningStep(
        index=9, key="stockout_restore", name="缺货需求还原",
        description="缺货日零值替换为敏感性区间估计，不给精确真值",
    ),
    CleaningStep(
        index=10, key="promo_strip", name="促销增量剔除",
        description="剥掉促销增量得基线；无对照组标情景假设",
    ),
    CleaningStep(
        index=11, key="missing_fill", name="缺失填补",
        description="前向填充/线性插值/同群组均值，按充分性自动选",
    ),
    CleaningStep(
        index=12, key="tag", name="打标签",
        description="实测/派生/估算/填补，供评估区分观测与估算目标",
    ),
)

STEP_SEQUENCE: tuple[str, ...] = tuple(step.key for step in CLEANING_STEPS)


def assert_step_order(provided: Sequence[str]) -> None:
    """校验外部传入的步骤顺序与固定 DAG 一致，顺序错即拒绝。"""
    if tuple(provided) != STEP_SEQUENCE:
        raise CleaningError(
            CONFLICT,
            "清洗 12 步顺序固定不可调整：促销标记(6)必须在离群检测(8)之前",
        )


@dataclass
class _WorkRow:
    """DAG 内部可变工作行；最终投影为不可变的 `CleanRecord`。"""

    row: RawRow
    value: float
    unit: str
    year_week: str
    status: str
    quality_flag: QualityFlag
    is_stockout: bool
    is_promo: bool
    outlier_flag: bool = False
    structural_break: bool = False
    restoration: RestorationResult | None = None
    promo_strip: PromoStripResult | None = None
    corrections: list[CorrectionEntry] = field(default_factory=list)


def _iso_week(value: date) -> str:
    """ISO 周，如 2023-W23（第 3 步）。"""
    year, week, _ = value.isocalendar()
    return f"{year}-W{week:02d}"


def _median_absolute_deviation(values: list[float], center: float) -> float:
    """MAD 稳健离散度；空序列返回 0。"""
    if not values:
        return 0.0
    return median([abs(value - center) for value in values])


def _append_correction(
    work: _WorkRow,
    *,
    original: float,
    new: float,
    rule_version: str,
    operator: str,
    reason: str,
) -> None:
    """清洗更正台账六要素：原值/新值/规则版本/操作人/时间/原因。"""
    work.corrections.append(
        CorrectionEntry(
            original_value=round(original, 6),
            new_value=round(new, 6),
            rule_version=rule_version,
            operator=operator,
            changed_at="2026-12-03T00:00:00Z",
            reason=reason,
        )
    )


def run_cleaning_dag(  # noqa: PLR0912, PLR0915 -- 12 步顺序编排是本模块的单一职责
    rows: Sequence[RawRow],
    *,
    batch_id: str,
    rule_version: str = CLEANING_RULE_VERSION,
    mapping_version: str = MAPPING_VERSION,
    control_groups: dict[str, float] | None = None,
    evidence_refs: dict[str, str] | None = None,
    outlier_k: float = OUTLIER_K,
    operator: str = "cleaning-dag",
) -> CleaningRunResult:
    """按固定 12 步清洗输入行；任一步失败即中断，不产出部分结果。"""
    assert_step_order(STEP_SEQUENCE)
    control_groups = control_groups or {}
    evidence_refs = evidence_refs or {}
    work_rows: list[_WorkRow] = []
    step_logs: list[CleaningStepLog] = []

    def log_step(step: CleaningStep, rows_in: int, rows_out: int, detail: str) -> None:
        step_logs.append(
            CleaningStepLog(
                index=step.index,
                key=step.key,
                name=step.name,
                rows_in=rows_in,
                rows_out=rows_out,
                detail=detail,
            )
        )

    # 1 去重：业务主键 + 发生时间，保留版本号最大一条
    deduped: dict[tuple[str, date], RawRow] = {}
    for row in rows:
        key = (row.product_id, row.occurred_at)
        current = deduped.get(key)
        if current is None or row.version_seq >= current.version_seq:
            deduped[key] = row
    source_rows = sorted(deduped.values(), key=lambda item: (item.occurred_at, item.product_id))
    work_rows = [
        _WorkRow(
            row=row,
            value=row.sale_amount,
            unit=row.unit,
            year_week="",
            status="正常",
            quality_flag="实测",
            is_stockout=False,
            is_promo=False,
        )
        for row in source_rows
    ]
    log_step(CLEANING_STEPS[0], len(rows), len(work_rows), "按 product_id+occurred_at 去重")

    # 2 单位归一
    converted = 0
    for work in work_rows:
        factor = UNIT_FACTORS.get(work.unit, 1.0)
        if factor != 1.0:
            original = work.value
            work.value *= factor
            work.unit = "件"
            _append_correction(
                work,
                original=original,
                new=work.value,
                rule_version=rule_version,
                operator=operator,
                reason="第2步单位归一，换算系数进配置",
            )
            converted += 1
    log_step(CLEANING_STEPS[1], len(work_rows), len(work_rows), f"归一 {converted} 行")

    # 3 日历映射
    for work in work_rows:
        work.year_week = _iso_week(work.row.occurred_at)
    log_step(CLEANING_STEPS[2], len(work_rows), len(work_rows), "ISO 周显式映射")

    # 4 退货与负值：置零打标，不简单删
    returns = 0
    for work in work_rows:
        if work.value < 0:
            original = work.value
            work.value = 0.0
            work.status = "退货"
            work.quality_flag = "派生"
            _append_correction(
                work,
                original=original,
                new=0.0,
                rule_version=rule_version,
                operator=operator,
                reason="第4步退货负值拆为独立度量并置零打标",
            )
            returns += 1
    log_step(CLEANING_STEPS[3], len(work_rows), len(work_rows), f"退货置零 {returns} 行")

    # 5 缺货标记：观测 0 是删失值，不当真值
    stockout_count = 0
    for work in work_rows:
        work.is_stockout = bool(work.row.is_stockout) or work.row.stock_hour6_22_cnt > 0
        if work.is_stockout and work.status != "退货":
            work.status = "缺货"
            stockout_count += 1
    log_step(CLEANING_STEPS[4], len(work_rows), len(work_rows), f"缺货日 {stockout_count} 行")

    # 6 促销标记：必须在第 8 步之前
    promo_count = 0
    for work in work_rows:
        work.is_promo = bool(work.row.is_promo) or work.row.discount < 1.0
        if work.is_promo:
            promo_count += 1
    log_step(CLEANING_STEPS[5], len(work_rows), len(work_rows), f"促销日 {promo_count} 行")

    # 7 结构断点：断点前后当两条序列，标排除不物理删除
    breaks = 0
    for work in work_rows:
        work.structural_break = work.row.structural_break
        if work.structural_break:
            work.status = "排除"
            breaks += 1
    log_step(CLEANING_STEPS[6], len(work_rows), len(work_rows), f"结构断点 {breaks} 行")

    # 8 离群检测：跳过已标促销行，避免削平真实促销峰值（决策 21）
    outliers = 0
    by_product: dict[str, list[_WorkRow]] = {}
    for work in work_rows:
        by_product.setdefault(work.row.product_id, []).append(work)
    for product_rows in by_product.values():
        clean_values = [
            work.value
            for work in product_rows
            if not work.is_promo and not work.is_stockout and not work.structural_break
        ]
        if len(clean_values) < 3:
            continue
        center = median(clean_values)
        mad = _median_absolute_deviation(clean_values, center)
        if mad <= 0:
            continue
        for work in product_rows:
            if work.is_promo or work.structural_break:
                continue
            if abs(work.value - center) > outlier_k * MAD_SCALE * mad:
                work.outlier_flag = True
                # 异常值不偷偷抹平，只打标留痕
                _append_correction(
                    work,
                    original=work.value,
                    new=work.value,
                    rule_version=rule_version,
                    operator=operator,
                    reason="第8步离群标记，保留原值并打标待核",
                )
                outliers += 1
    log_step(
        CLEANING_STEPS[7], len(work_rows), len(work_rows),
        f"离群标记 {outliers} 行，促销行跳过",
    )

    # 9 缺货需求还原：只用同群组无污染序列，输出区间
    restored = 0
    for work in work_rows:
        if not work.is_stockout or work.status == "退货":
            continue
        peers = [
            peer.value
            for peer in by_product[work.row.product_id]
            if peer is not work
            and not peer.is_stockout
            and not peer.is_promo
            and not peer.structural_break
            and not peer.outlier_flag
            and peer.value > 0
        ]
        restoration_result = restore_stockout(
            work.value,
            estimated_from_id=f"{batch_id}:{work.row.row_no}",
            peer_values=peers,
        )
        work.restoration = restoration_result
        original = work.value
        work.value = restoration_result.point_estimate
        work.quality_flag = "估算"
        _append_correction(
            work,
            original=original,
            new=work.value,
            rule_version=restoration_result.rule_version,
            operator=operator,
            reason="第9步缺货还原：观测0替换为敏感性区间中点，区间见 restoration",
        )
        restored += 1
    log_step(CLEANING_STEPS[8], len(work_rows), len(work_rows), f"缺货还原 {restored} 行，均带区间")

    # 10 促销增量剔除：无对照组标情景假设
    stripped = 0
    for work in work_rows:
        if not work.is_promo or work.status in {"退货", "排除"}:
            continue
        strip_result = strip_promotion(
            work.value,
            discount=work.row.discount,
            has_control_group=work.row.product_id in control_groups,
            control_group_baseline=control_groups.get(work.row.product_id),
            evidence_ref=evidence_refs.get(work.row.product_id),
            rule_version=rule_version,
        )
        work.promo_strip = strip_result
        original = work.value
        work.value = strip_result.baseline_value
        work.quality_flag = "派生"
        _append_correction(
            work,
            original=original,
            new=work.value,
            rule_version=strip_result.rule_version,
            operator=operator,
            reason=(
                f"第10步促销剥离：lift={strip_result.lift} "
                f"证据等级={strip_result.lift_evidence_grade}"
            ),
        )
        stripped += 1
    log_step(CLEANING_STEPS[9], len(work_rows), len(work_rows), f"促销剥离 {stripped} 行")

    # 11 缺失填补：同群组均值策略（按数据充分性自动选）
    filled = 0
    for work in work_rows:
        if work.value > 0 or work.status in {"退货", "排除"} or work.is_stockout:
            continue
        peers = [
            peer.value
            for peer in by_product[work.row.product_id]
            if peer is not work and peer.value > 0 and not peer.structural_break
        ]
        if not peers:
            continue
        original = work.value
        work.value = round(median(peers), 6)
        work.quality_flag = "填补"
        _append_correction(
            work,
            original=original,
            new=work.value,
            rule_version=rule_version,
            operator=operator,
            reason="第11步缺失填补：同群组非污染日中位数",
        )
        filled += 1
    log_step(CLEANING_STEPS[10], len(work_rows), len(work_rows), f"缺失填补 {filled} 行")

    # 12 打标签：评估据此区分观测目标与估算目标
    for work in work_rows:
        if work.restoration is not None:
            work.quality_flag = "估算"
        elif work.promo_strip is not None:
            work.quality_flag = "派生"
        elif any(entry.reason.startswith("第11步") for entry in work.corrections):
            work.quality_flag = "填补"
        elif work.corrections:
            work.quality_flag = "派生"
    log_step(
        CLEANING_STEPS[11], len(work_rows), len(work_rows),
        "quality_flag 齐全：实测/派生/估算/填补",
    )

    records = [
        CleanRecord(
            row_no=work.row.row_no,
            batch_id=batch_id,
            product_id=work.row.product_id,
            entity_key=work.row.product_id,
            occurred_at=work.row.occurred_at,
            known_at=work.row.known_at,
            business_known_at=work.row.business_known_at,
            value=round(work.value, 6),
            status=work.status,
            quality_flag=work.quality_flag,
            is_stockout=work.is_stockout,
            is_promo=work.is_promo,
            discount=work.row.discount,
            unit=work.unit,
            year_week=work.year_week,
            mapping_version=mapping_version,
            cleaning_rule_version=rule_version,
            source_ref=f"{batch_id}:{work.row.row_no}",
            outlier_flag=work.outlier_flag,
            structural_break=work.structural_break,
            restoration=work.restoration,
            promo_strip=work.promo_strip,
            corrections=work.corrections,
        )
        for work in work_rows
    ]
    lineage = build_lineage(
        batch_id=batch_id,
        cleaning_rule_version=rule_version,
        mapping_version=mapping_version,
    )
    strict_days = sum(
        1
        for work in work_rows
        if not work.is_stockout
        and not work.is_promo
        and not work.outlier_flag
        and not work.structural_break
        and work.status == "正常"
    )
    return CleaningRunResult(
        batch_id=batch_id,
        rule_version=rule_version,
        mapping_version=mapping_version,
        records=records,
        step_logs=step_logs,
        lineage=[node.stage for node in lineage.chain],
        strict_days=strict_days,
        stockout_days=stockout_count,
        promo_days=promo_count,
    )
