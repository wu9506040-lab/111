"""F06 语义映射 + F07 数据血缘（施工图纸 §3.5.1 / §3.4）。

AI 只提出映射建议，必须人工确认才生效；每次变更留版本 Diff。
批次号是全部追溯的根，血缘链任一级缺失即 `complete=false`。
"""

from __future__ import annotations

from collections.abc import Sequence

from backend.app.core.profiling.error_codes import FORBIDDEN, CleaningError
from backend.app.core.profiling.models import (
    LineageChain,
    LineageNode,
    MappingSuggestion,
)

SUGGESTION_RULE_VERSION = "1.0.0"

# 客户原始字段 → (标准业务实体, 转换动作)。新增客户只改此表/适配器，核心代码零改动。
SEMANTIC_MAP: dict[str, tuple[str, str]] = {
    "occurred_at": ("time", "解析为业务发生日，不作知识边界"),
    "known_at": ("time", "解析为系统首获知日，模拟字段需标注"),
    "business_known_at": ("time", "经审批的业务可知日，须带审批引用"),
    "product_id": ("product", "SKU 编码原样映射"),
    "city_id": ("location", "城市层级键"),
    "store_id": ("location", "门店层级键"),
    "sales_channel": ("channel", "渠道枚举归一，模拟字段需标注"),
    "sale_amount": ("sales", "归一化日销量，非绝对销量"),
    "stock_hour6_22_cnt": ("inventory", "缺货小时数，>0 记缺货日"),
    "discount": ("promotion", "折扣率，<1 记促销"),
    "holiday_flag": ("event", "节假日标记，类别由生成列判定"),
    "activity_flag": ("event", "营销活动标记，类别由生成列判定"),
    "list_price": ("price", "挂牌价，模拟字段不进数值结论"),
    "unit_cost": ("cost", "单位成本，模拟字段不进数值结论"),
}


def suggest_mappings(source_fields: Sequence[str]) -> list[MappingSuggestion]:
    """生成语义映射建议：命中配置表给高置信度，未知字段强制人工确认。"""
    suggestions: list[MappingSuggestion] = []
    for field in source_fields:
        target_entity, transform = SEMANTIC_MAP.get(field, ("待人工确认", "需人工指定映射"))
        suggestions.append(
            MappingSuggestion(
                source_field=field,
                target_entity=target_entity,
                transform=transform,
                confidence=0.95 if field in SEMANTIC_MAP else 0.3,
                rule_version=SUGGESTION_RULE_VERSION,
                status="proposed",
            )
        )
    return suggestions


def confirm_mapping(
    suggestion: MappingSuggestion,
    *,
    confirm_by: str,
    evidence_ref: str,
) -> MappingSuggestion:
    """人工确认映射建议才生效；缺确认人或证据引用一律拒绝（决策 26）。"""
    if not confirm_by or not evidence_ref:
        raise CleaningError(
            FORBIDDEN,
            "语义映射必须带 confirm_by 与 evidence_ref 才可由 proposed 转 confirmed",
        )
    if suggestion.status != "proposed":
        raise CleaningError(FORBIDDEN, "仅 proposed 状态的映射建议可确认")
    return suggestion.model_copy(
        update={
            "status": "confirmed",
            "confirm_by": confirm_by,
            "evidence_ref": evidence_ref,
            "diff": f"{suggestion.target_entity}: proposed -> confirmed by {confirm_by}",
        }
    )


def build_lineage(
    *,
    batch_id: str,
    cleaning_rule_version: str,
    mapping_version: str,
    restore_rule_version: str = "1.0.0",
    feature_set_version: str = "",
    model_version: str = "",
    forecast_run_id: str = "",
    evaluation_run_id: str = "",
    timestamp: str = "",
) -> LineageChain:
    """按施工图纸 §3.4 的链顺序展开血缘；缺任一级 `complete=false`。

    原文称"八级链"但逐级列出 9 个节点，此处按原文列全，不擅自删级。
    """
    stages: tuple[tuple[str, str, str], ...] = (
        ("数据源", batch_id, "source-1.0.0"),
        ("摄入批次", batch_id, "ingest-1.0.0"),
        ("原始行", f"{batch_id}:row", "ods-1.0.0"),
        ("清洗规则版本", batch_id, cleaning_rule_version),
        ("标准事实版本", batch_id, cleaning_rule_version),
        ("特征集版本", feature_set_version, mapping_version),
        ("模型工件", model_version, restore_rule_version),
        ("预测运行", forecast_run_id, model_version),
        ("评估运行", evaluation_run_id, "eval-1.0.0"),
    )
    chain = [
        LineageNode(
            stage=stage,
            ref_id=ref_id,
            version=version,
            timestamp=timestamp,
        )
        for stage, ref_id, version in stages
    ]
    complete = all(node.ref_id and node.version for node in chain)
    return LineageChain(chain=chain, complete=complete)
