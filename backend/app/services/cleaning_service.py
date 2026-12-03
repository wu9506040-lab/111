"""T02 服务层：批次接入 / 12 步清洗编排 / 三口径聚合 / 语义映射确认。

M1 用进程内注册表承接临时数据输入，将来整体替换为企业数据库；
目录、函数签名与契约按终态定，调用方无需改动。
服务层不解析 HTTP、不拼 SQL，只做业务编排与事务边界（本阶段为内存边界）。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from datetime import datetime, time, timezone

from backend.app.core.profiling.actual_basis import assert_triple_complete, build_triple
from backend.app.core.profiling.cleaning_dag import (
    CLEANING_RULE_VERSION,
    MAPPING_VERSION,
    run_cleaning_dag,
)
from backend.app.core.profiling.error_codes import (
    ACTUAL_BASIS_INCOMPLETE,
    BATCH_NOT_FOUND,
    FORBIDDEN,
    NOT_FOUND,
    CleaningError,
)
from backend.app.core.profiling.models import (
    ActualBasisTriple,
    BatchRecord,
    CleaningRunResult,
    LineageChain,
    MappingSuggestion,
    RawRow,
    RestorationResult,
    RuleVersions,
)
from backend.app.core.profiling.restoration import RESTORE_RULE_VERSION
from backend.app.core.profiling.semantics import (
    build_lineage,
    confirm_mapping,
    suggest_mappings,
)
from backend.app.core.temporal.knowledge_time import (
    is_knowledge_visible,
    require_aware,
)

# M1 内存注册表：临时输入，将来替换为 DB 仓储，函数签名不变。
_BATCHES: dict[str, BatchRecord] = {}
_RAW_ROWS: dict[str, list[RawRow]] = {}
_CLEANING_RESULTS: dict[str, CleaningRunResult] = {}


def _as_utc(value: datetime) -> datetime:
    """把日期规范化为 UTC aware datetime，供知识边界判定使用。"""
    require_aware(value, field="as_of")
    return value.astimezone(timezone.utc)


def _row_boundary(row: RawRow) -> datetime:
    """行的知识边界时间：business_known_at 经审批后替代 known_at。"""
    base = row.business_known_at or row.known_at
    return datetime.combine(base, time.min, tzinfo=timezone.utc)


def assert_knowledge_boundary(
    rows: Sequence[RawRow],
    *,
    as_of: datetime,
) -> list[RawRow]:
    """按 T01 的 COALESCE 口径截断：只返回 knowledge_time <= as_of 的行。

    `as_of` 缺失或 naive 一律拒绝，不回填默认值（决策 18 / W2）。
    """
    boundary = _as_utc(as_of)
    visible: list[RawRow] = []
    for row in rows:
        known_at = datetime.combine(row.known_at, time.min, tzinfo=timezone.utc)
        business_known_at = (
            datetime.combine(row.business_known_at, time.min, tzinfo=timezone.utc)
            if row.business_known_at is not None
            else None
        )
        if not is_knowledge_visible(
            business_known_at=business_known_at,
            known_at=known_at,
            as_of=boundary,
        ):
            # 行级截断不抛异常：整个批次中晚于 as_of 的行被排除，不污染训练集。
            continue
        visible.append(row)
    return visible


def create_batch(
    rows: Sequence[RawRow],
    *,
    source_type: str,
    source_ref: str,
    expected_schema_version: str,
    raw_bytes: bytes | None = None,
) -> BatchRecord:
    """接入一批 34 列原始数据：贴批次号 + 文件字节 sha256，原样留底。

    同文件重复导入命中幂等键，返回既有批次，不重复落行。
    """
    if not rows:
        raise CleaningError(ACTUAL_BASIS_INCOMPLETE, "空批次不予接入")
    payload = raw_bytes
    if payload is None:
        payload = "\n".join(
            json.dumps(row.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
            for row in rows
        ).encode("utf-8")
    sha256 = hashlib.sha256(payload).hexdigest()
    batch_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{source_ref}|{sha256}"))

    existing = _BATCHES.get(batch_id)
    if existing is not None:
        return existing

    first = rows[0]
    grades = {
        "known_at_grade": first.known_at_grade,
        "price_cost_grade": first.price_cost_grade,
        "channel_grade": first.channel_grade,
        "business_known_grade": first.business_known_grade,
    }
    batch = BatchRecord(
        batch_id=batch_id,
        sha256=sha256,
        row_count=len(rows),
        source_type=source_type,
        source_ref=source_ref,
        status="succeeded",
        ingested_at=datetime.now(tz=timezone.utc),
        expected_schema_version=expected_schema_version,
        evidence_grades=grades,
        real_fields=[field for field in first.real_fields.split(",") if field],
        mapping_version=MAPPING_VERSION,
        cleaning_rule_version=CLEANING_RULE_VERSION,
    )
    _BATCHES[batch_id] = batch
    _RAW_ROWS[batch_id] = list(rows)
    return batch


def get_batch(batch_id: str) -> BatchRecord:
    """按批次号查接入状态、行数与指纹。"""
    batch = _BATCHES.get(batch_id)
    if batch is None:
        raise CleaningError(BATCH_NOT_FOUND, f"批次不存在：{batch_id}")
    return batch


def list_batches() -> list[BatchRecord]:
    """列出已接入批次，供治理页批次列表渲染。"""
    return list(_BATCHES.values())


def run_cleaning(
    batch_id: str,
    *,
    as_of: datetime,
    control_groups: dict[str, float] | None = None,
    evidence_refs: dict[str, str] | None = None,
) -> CleaningRunResult:
    """触发固定 12 步清洗；先按 as_of 做知识边界截断，再编排 DAG。"""
    _as_utc(as_of)
    batch = get_batch(batch_id)
    visible = assert_knowledge_boundary(_RAW_ROWS[batch_id], as_of=as_of)
    result = run_cleaning_dag(
        visible,
        batch_id=batch.batch_id,
        rule_version=batch.cleaning_rule_version,
        mapping_version=batch.mapping_version,
        control_groups=control_groups,
        evidence_refs=evidence_refs,
    )
    _CLEANING_RESULTS[batch_id] = result
    return result


def get_cleaning_result(batch_id: str) -> CleaningRunResult:
    """查一次清洗的完整结果：12 步留痕 + 更正台账 + 血缘。"""
    result = _CLEANING_RESULTS.get(batch_id)
    if result is None:
        raise CleaningError(NOT_FOUND, f"批次尚未清洗：{batch_id}")
    return result


def build_actual_basis(
    result: CleaningRunResult,
    *,
    as_of: datetime,
) -> ActualBasisTriple:
    """由清洗结果聚合三口径：严格 / 还原 / 全量一次拿全。"""
    boundary = _as_utc(as_of)
    records = result.records
    if not records:
        raise CleaningError(ACTUAL_BASIS_INCOMPLETE, "无可用记录，三口径不予渲染")
    total = len(records)

    strict_records = [
        record
        for record in records
        if record.quality_flag == "实测"
        and not record.is_stockout
        and not record.is_promo
        and not record.outlier_flag
        and not record.structural_break
    ]
    strict_value = (
        sum(record.value for record in strict_records) / len(strict_records)
        if strict_records
        else 0.0
    )
    strict_coverage = len(strict_records) / total

    restorations: list[RestorationResult] = []
    for record in records:
        if record.restoration is not None:
            restorations.append(record.restoration)
    if restorations:
        restored_value = sum(item.point_estimate for item in restorations) / len(restorations)
        restored_interval = (
            min(item.interval_low for item in restorations),
            max(item.interval_high for item in restorations),
        )
    else:
        # 无缺货日：仍给带区间与规则版本的还原栏，保证三栏齐全
        overall = sum(record.value for record in records) / total
        restored_value = overall
        restored_interval = (round(overall * 0.85, 6), round(overall * 1.15, 6))

    # 全量口径取原始观测：还原/剥离行的首条更正 original_value 即观测原值
    observed_values = [
        record.corrections[0].original_value if record.corrections else record.value
        for record in records
    ]
    full_value = sum(observed_values) / total
    pollution_codes: list[str] = []
    if result.stockout_days:
        pollution_codes.append("缺货")
    if result.promo_days:
        pollution_codes.append("促销")
    if any(record.status == "退货" for record in records):
        pollution_codes.append("退货")
    pollution_rate = (
        result.stockout_days + result.promo_days + sum(
            1 for record in records if record.status == "退货"
        )
    ) / total

    triple = build_triple(
        strict_value=round(strict_value, 6),
        strict_coverage_rate=round(strict_coverage, 6),
        strict_n_points=len(strict_records),
        restored_value=round(restored_value, 6),
        restored_interval=restored_interval,
        restored_rule_version=RESTORE_RULE_VERSION,
        restored_n_points=len(restorations),
        full_value=round(full_value, 6),
        full_pollution_rate=round(pollution_rate, 6),
        full_pollution_codes=pollution_codes,
        full_n_points=total,
        rule_versions=RuleVersions(
            restore=RESTORE_RULE_VERSION,
            comparability="1.0.0",
            cleaning=result.rule_version,
            mapping=result.mapping_version,
        ),
        strict_verdict="通过" if strict_coverage >= 0.8 else "证据不足",
        restored_verdict="证据不足",
        full_verdict="证据不足",
    )
    triple.disclaimer = (
        f"as_of={boundary.isoformat()}；三套实际值口径同时呈现，"
        "单一口径不得单独作为达标依据"
    )
    assert_triple_complete(triple)
    return triple


def get_triples(batch_id: str, *, as_of: datetime) -> ActualBasisTriple:
    """三口径同屏入口：缺一栏即 422 `ACTUAL_BASIS_INCOMPLETE`。"""
    _as_utc(as_of)
    result = get_cleaning_result(batch_id)
    return build_actual_basis(result, as_of=as_of)


def suggest_semantic_mappings(source_fields: Sequence[str]) -> list[MappingSuggestion]:
    """F06 语义映射建议：只起草，状态 proposed。"""
    return suggest_mappings(source_fields)


def confirm_semantic_mapping(
    suggestion: MappingSuggestion,
    *,
    confirm_by: str,
    evidence_ref: str,
) -> MappingSuggestion:
    """F06 人工确认映射才生效；确认人与证据引用缺一不可。"""
    if not confirm_by or not evidence_ref:
        raise CleaningError(FORBIDDEN, "语义映射确认必须带 confirm_by 与 evidence_ref")
    return confirm_mapping(
        suggestion, confirm_by=confirm_by, evidence_ref=evidence_ref
    )


def get_lineage(batch_id: str) -> LineageChain:
    """F07 八级血缘反查；批次不存在即拒绝。"""
    batch = get_batch(batch_id)
    return build_lineage(
        batch_id=batch.batch_id,
        cleaning_rule_version=batch.cleaning_rule_version,
        mapping_version=batch.mapping_version,
    )
