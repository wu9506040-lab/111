"""S-PIPE-T04 第 4 步：标准长表 → 入场券草稿 / 非标准表 → 人工轨道。

权威源：8步流水线-设计.md §1 / §2 接口 5、SDD规格-8步流水线.md A12–A14、
施工图纸-终版.md §8.3 / §8.5 / §15.2 / §15.3。

复用（只读 import，不改）：
- ``core/features/factor_registry.py``：``ADMISSION_FIELDS``、``FeatureRegisterRequest``、
  ``FeatureCard``、``check_plugin_card`` —— 入场券 12 项与 describe 一致性只此一处；
- ``services/pipeline/shared/*``：错误码、状态机、引用生成。

算子纪律：``RECIPES`` 是**封闭**的既有算子配方表；本服务只按 ``recipe_ref`` 选取
配方并组合其已有算子，不生成、不注册新算子。配方之外的形态一律转人工轨道。
草稿生命周期恒为「草稿 / 已注册未启用」，``feature_id`` 恒为 ``None``。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Final, Literal

from pydantic import ValidationError

from backend.app.core.contracts.requests import ContractViolation
from backend.app.core.features.factor_registry import (
    ADMISSION_FIELDS,
    FEATURE_ADMISSION_INCOMPLETE,
    FeatureCard,
    FeatureDomainError,
    FeatureRegisterRequest,
    check_plugin_card,
)
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.pipeline.shared.errors import (
    PIPE_KNOWN_AT_ASSERT,
    PIPE_MANUAL_MODELING_REQUIRED,
    PipelineError,
)
from backend.app.services.pipeline.shared.refs import deterministic_ref
from backend.app.services.pipeline.shared.state_machine import (
    LIFE_UNREGISTERED,
    STAGE_DRAFT,
    can_enter_prediction,
)

Grain = Literal["SKU", "SKU×仓", "品类", "仓", "日", "周", "SKU×周", "仓×周"]
KnownAtStrategy = Literal["event_time", "first_ingest", "business_declared"]

DRAFT_STATUS: Final = "草稿"
DRAFT_VERSION: Final = "1.0.0"
DRAFT_EVIDENCE_GRADE: Final = "品类默认"
MANUAL_VERDICT: Final = "已终止"
MANUAL_NEXT_ACTION: Final = "补充说明后重提"
STANDARD_TABLE_SHAPE: Final = "long"

# 封闭算子白名单：配方只能从这些既有算子中组合，不生成新算子。
KNOWN_OPERATORS: Final[frozenset[str]] = frozenset(
    {
        "group_by",
        "aggregate",
        "aggregate:sum",
        "aggregate:mean",
        "lag",
        "rolling_mean",
        "ratio",
        "zscore",
        "calendar_flag",
    }
)

_SEMANTIC_RE: Final = re.compile(r"[^a-z0-9_]")


@dataclass(frozen=True)
class OperatorRecipe:
    """一条既有算子配方：只声明组合顺序，不承载新算子实现。"""

    recipe_ref: str
    operators: tuple[str, ...]
    semantic_suffix: str
    definition_template: str
    grain: Grain
    unit: str


# 既有配方全集（封闭）：标准长表只能命中这里的 recipe_ref。
RECIPES: Final[Mapping[str, OperatorRecipe]] = MappingProxyType(
    {
        recipe.recipe_ref: recipe
        for recipe in (
            OperatorRecipe(
                recipe_ref="long.sum_by_dim",
                operators=("group_by", "aggregate:sum"),
                semantic_suffix="long_dim_sum",
                definition_template="按维度 {dimensions} 在 {date_column} 上汇总 {value_column}",
                grain="SKU×周",
                unit="定量",
            ),
            OperatorRecipe(
                recipe_ref="long.mean_by_dim",
                operators=("group_by", "aggregate:mean"),
                semantic_suffix="long_dim_mean",
                definition_template="按维度 {dimensions} 在 {date_column} 上求 {value_column} 均值",
                grain="SKU×周",
                unit="定量",
            ),
            OperatorRecipe(
                recipe_ref="long.lag_rolling",
                operators=("group_by", "lag", "rolling_mean"),
                semantic_suffix="long_lag_rolling",
                definition_template=(
                    "按维度 {dimensions} 对 {value_column} 取滞后与滚动均值（{date_column}）"
                ),
                grain="SKU×周",
                unit="定量",
            ),
            OperatorRecipe(
                recipe_ref="long.ratio_to_group",
                operators=("group_by", "aggregate:sum", "ratio"),
                semantic_suffix="long_group_ratio",
                definition_template=(
                    "按维度 {dimensions} 计算 {value_column} 相对群合计的占比（{date_column}）"
                ),
                grain="SKU×周",
                unit="比例",
            ),
            OperatorRecipe(
                recipe_ref="long.zscore",
                operators=("group_by", "zscore"),
                semantic_suffix="long_dim_zscore",
                definition_template=(
                    "按维度 {dimensions} 对 {value_column} 做标准化（{date_column}）"
                ),
                grain="SKU×周",
                unit="标准分",
            ),
        )
    }
)


@dataclass(frozen=True)
class DraftInput:
    """一条候选的草稿输入：来源元数据 + 标准长表形态 + 插件 describe 声明。"""

    tenant_id: str
    candidate_ref: str
    confirmation_ref: str
    recipe_ref: str
    source_system: str
    source_ref: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    coverage: float
    coverage_sample_n: int
    known_at_strategy: KnownAtStrategy
    business_known_approval_ref: str | None = None
    owner_role: str = "algorithm_engineer"
    display_name: str | None = None
    table_shape: str = STANDARD_TABLE_SHAPE
    dimensions: tuple[str, ...] = ()
    date_column: str | None = None
    value_column: str | None = None
    plugin_ref: str = ""
    plugin_semantic_name: str = ""
    plugin_grain: str = ""
    plugin_unit: str = ""
    plugin_known_at_strategy: str = ""
    value_domain: Mapping[str, object] = field(default_factory=dict)
    business_known_at: datetime | None = None


@dataclass(frozen=True)
class FactorDraft:
    """入场券草稿对象：12 项元数据 + 草稿态；``feature_id`` 恒空。"""

    draft_ref: str
    tenant_id: str
    candidate_ref: str
    feature_id: None
    semantic_name: str
    display_name: str
    definition: str
    source_system: str
    source_ref: str
    grain: str
    unit: str
    known_at_strategy: str
    coverage: float
    coverage_sample_n: int
    evidence_grade: str
    version: str
    plugin_ref: str
    owner_role: str
    confirmation_ref: str
    status: str
    stage: str
    lifecycle_state: str
    recipe_ref: str
    operators: tuple[str, ...]
    plugin_card: FeatureCard
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    business_known_at: datetime | None = None
    business_known_approval_ref: str | None = None
    prediction_eligible: bool = False

    def as_row(self) -> dict[str, object]:
        """映射到生命周期表的草稿行：无 ``feature_id``、不进预测视图。"""
        return {
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "version": self.version,
            "state": self.lifecycle_state,
            "from_state": None,
            "confirmation_ref": self.confirmation_ref,
            "promote_ref": None,
            "evidence_grade": self.evidence_grade,
            "owner_role": self.owner_role,
            "reason_code": "PIPE_DRAFT_CREATED",
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
            "business_known_at": self.business_known_at,
        }

    def as_dict(self) -> dict[str, object]:
        """草稿全文：12 项入场券 + 插件卡 + 算子留痕 + 状态（供 API 与验收取证）。"""
        return {
            **{name: getattr(self, name) for name in ADMISSION_FIELDS},
            "draft_ref": self.draft_ref,
            "tenant_id": self.tenant_id,
            "candidate_ref": self.candidate_ref,
            "feature_id": self.feature_id,
            "display_name": self.display_name,
            "status": self.status,
            "stage": self.stage,
            "lifecycle_state": self.lifecycle_state,
            "recipe_ref": self.recipe_ref,
            "operators": list(self.operators),
            "plugin_card": {
                "plugin_ref": self.plugin_card.plugin_ref,
                "semantic_name": self.plugin_card.semantic_name,
                "grain": self.plugin_card.grain,
                "unit": self.plugin_card.unit,
                "known_at_strategy": self.plugin_card.known_at_strategy,
                "value_domain": dict(self.plugin_card.value_domain),
            },
            "business_known_at": self.business_known_at,
            "business_known_approval_ref": self.business_known_approval_ref,
            "prediction_eligible": self.prediction_eligible,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
        }


@dataclass(frozen=True)
class ManualRouting:
    """非标准形态 / 无匹配配方：转人工轨道，不阻塞同批标准表。"""

    tenant_id: str
    candidate_ref: str
    stop_reason_code: str
    stage: str
    verdict: str
    reason: str
    next_action: str
    recipe_ref: str
    table_shape: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "candidate_ref": self.candidate_ref,
            "stop_reason_code": self.stop_reason_code,
            "stage": self.stage,
            "verdict": self.verdict,
            "reason": self.reason,
            "next_action": self.next_action,
            "recipe_ref": self.recipe_ref,
            "table_shape": self.table_shape,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
        }


@dataclass(frozen=True)
class DraftRejection:
    """单条草稿被拒：入场券缺字段 / describe 不一致，带权威码与差异说明。"""

    tenant_id: str
    candidate_ref: str
    code: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "candidate_ref": self.candidate_ref,
            "code": self.code,
            "message": self.message,
        }


@dataclass(frozen=True)
class DraftBatchResult:
    """批式草稿结果：标准表草稿、人工轨道、被拒三路互不影响。"""

    drafts: tuple[FactorDraft, ...]
    manual_routings: tuple[ManualRouting, ...]
    rejections: tuple[DraftRejection, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "drafts": [item.as_dict() for item in self.drafts],
            "manual_routings": [item.as_dict() for item in self.manual_routings],
            "rejections": [item.as_dict() for item in self.rejections],
        }


def _semantic_name(recipe: OperatorRecipe, candidate_ref: str) -> str:
    """由既有配方语义名 + 候选引用拼出合法语义名（不造新算子/新结论词）。"""
    suffix = _SEMANTIC_RE.sub("_", candidate_ref.lower()).strip("_")[:24]
    if not suffix:
        suffix = "draft"
    name = f"{recipe.semantic_suffix}_{suffix}"
    return name[:63]


def _assert_input_time(inp: DraftInput) -> None:
    """三时间字段守卫：aware + known_at / occurred_at 不越过 as_of。"""
    require_aware(inp.as_of, field="as_of")
    require_aware(inp.known_at, field="known_at")
    require_aware(inp.occurred_at, field="occurred_at")
    if inp.known_at > inp.as_of or inp.occurred_at > inp.as_of:
        raise PipelineError(
            PIPE_KNOWN_AT_ASSERT,
            "草稿输入 known_at / occurred_at 越过 as_of，整批拒绝，不写部分结果",
        )
    if inp.business_known_at is not None:
        require_aware(inp.business_known_at, field="business_known_at")
        if inp.business_known_at > inp.known_at:
            raise PipelineError(
                PIPE_KNOWN_AT_ASSERT, "business_known_at 不得晚于 known_at"
            )


def _is_standard_long_table(inp: DraftInput) -> bool:
    """标准长表 = 维度 + 日期 + 数值三要素齐全，且命中封闭配方表。"""
    return (
        inp.table_shape == STANDARD_TABLE_SHAPE
        and bool(inp.dimensions)
        and bool(inp.date_column)
        and bool(inp.value_column)
        and inp.recipe_ref in RECIPES
    )


def _manual_routing(inp: DraftInput, reason: str) -> ManualRouting:
    return ManualRouting(
        tenant_id=inp.tenant_id,
        candidate_ref=inp.candidate_ref,
        stop_reason_code=PIPE_MANUAL_MODELING_REQUIRED,
        stage=STAGE_DRAFT,
        verdict=MANUAL_VERDICT,
        reason=reason,
        next_action=MANUAL_NEXT_ACTION,
        recipe_ref=inp.recipe_ref,
        table_shape=inp.table_shape,
        as_of=inp.as_of,
        known_at=inp.known_at,
        occurred_at=inp.occurred_at,
    )


def generate_draft(inp: DraftInput) -> FactorDraft | ManualRouting:
    """单条候选建草稿：非标准转人工；标准走入场券校验 + describe 一致性。

    入场券 12 项由 ``FeatureRegisterRequest.model_validate`` 逐字段 fail-closed；
    ``describe()`` 一致性由 ``check_plugin_card`` 逐字段核对，不一致列差异字段。
    任何路径都不产生 ``feature_id``、不跃迁到「启用 / 已发布」。
    """
    _assert_input_time(inp)
    if inp.table_shape != STANDARD_TABLE_SHAPE:
        return _manual_routing(inp, "非标准长表形态，既有配方不匹配，转人工建模轨道")
    if inp.recipe_ref not in RECIPES:
        return _manual_routing(inp, "算子库无匹配配方，转人工建模轨道")
    if not inp.dimensions or not inp.date_column or not inp.value_column:
        return _manual_routing(inp, "标准长表缺维度 / 日期 / 数值三要素，转人工建模轨道")

    recipe = RECIPES[inp.recipe_ref]
    semantic_name = _semantic_name(recipe, inp.candidate_ref)
    # 配方绑定插件身份；describe 由插件显式声明，两者不一致即 FEATURE_PLUGIN_MISMATCH。
    plugin_ref = f"features.{recipe.recipe_ref}"
    definition = recipe.definition_template.format(
        dimensions="、".join(inp.dimensions),
        date_column=inp.date_column,
        value_column=inp.value_column,
    )
    payload: dict[str, object] = {
        "semantic_name": semantic_name,
        "display_name": inp.display_name or f"{recipe.semantic_suffix}（草稿）",
        "definition": definition,
        "source_system": inp.source_system,
        "source_ref": inp.source_ref,
        "grain": recipe.grain,
        "unit": recipe.unit,
        "known_at_strategy": inp.known_at_strategy,
        "coverage": inp.coverage,
        "coverage_sample_n": inp.coverage_sample_n,
        "evidence_grade": DRAFT_EVIDENCE_GRADE,
        "version": DRAFT_VERSION,
        "plugin_ref": plugin_ref,
        "owner_role": inp.owner_role,
        "business_known_approval_ref": inp.business_known_approval_ref,
        "confirmation_ref": inp.confirmation_ref,
    }
    # 直接复用 core/features/factor_registry.py 的入场券校验（12 项 fail-closed）。
    request = FeatureRegisterRequest.model_validate(payload)

    # describe() 由既有插件声明；缺省时取配方声明（配方与草稿同源），显式传值才做差异核对。
    card = FeatureCard(
        plugin_ref=inp.plugin_ref or plugin_ref,
        semantic_name=inp.plugin_semantic_name or request.semantic_name,
        grain=inp.plugin_grain or request.grain,
        unit=inp.plugin_unit or request.unit,
        known_at_strategy=inp.plugin_known_at_strategy or request.known_at_strategy,
        value_domain=dict(inp.value_domain),
    )
    check_plugin_card(request, card)

    if can_enter_prediction(LIFE_UNREGISTERED):
        raise PipelineError(
            FEATURE_ADMISSION_INCOMPLETE,
            "草稿态不得进入预测输入（生命周期状态机不变量被破坏）",
        )

    return FactorDraft(
        draft_ref=deterministic_ref(
            "evidence", inp.tenant_id, inp.candidate_ref, inp.recipe_ref, inp.as_of.isoformat()
        ),
        tenant_id=inp.tenant_id,
        candidate_ref=inp.candidate_ref,
        feature_id=None,
        semantic_name=request.semantic_name,
        display_name=request.display_name,
        definition=request.definition,
        source_system=request.source_system,
        source_ref=request.source_ref,
        grain=request.grain,
        unit=request.unit,
        known_at_strategy=request.known_at_strategy,
        coverage=request.coverage,
        coverage_sample_n=request.coverage_sample_n,
        evidence_grade=request.evidence_grade,
        version=request.version,
        plugin_ref=request.plugin_ref,
        owner_role=request.owner_role,
        confirmation_ref=request.confirmation_ref,
        status=DRAFT_STATUS,
        stage=STAGE_DRAFT,
        lifecycle_state=LIFE_UNREGISTERED,
        recipe_ref=recipe.recipe_ref,
        operators=recipe.operators,
        plugin_card=card,
        as_of=inp.as_of,
        known_at=inp.known_at,
        occurred_at=inp.occurred_at,
        business_known_at=inp.business_known_at,
        business_known_approval_ref=inp.business_known_approval_ref,
        prediction_eligible=can_enter_prediction(LIFE_UNREGISTERED),
    )


def generate_drafts(inputs: Sequence[DraftInput]) -> DraftBatchResult:
    """混投批式建草稿：一条异常不阻塞同批标准长表。"""
    drafts: list[FactorDraft] = []
    manuals: list[ManualRouting] = []
    rejections: list[DraftRejection] = []
    for inp in inputs:
        try:
            result = generate_draft(inp)
        except (FeatureDomainError, PipelineError, ContractViolation, ValidationError) as exc:
            code = getattr(exc, "code", FEATURE_ADMISSION_INCOMPLETE)
            message = getattr(exc, "message", None) or str(exc)
            rejections.append(
                DraftRejection(inp.tenant_id, inp.candidate_ref, str(code), str(message))
            )
            continue
        if isinstance(result, ManualRouting):
            manuals.append(result)
        else:
            drafts.append(result)
    return DraftBatchResult(tuple(drafts), tuple(manuals), tuple(rejections))


# 草稿索引：供 T05 / API 只读消费；真库持久化由主理人统一收口。
_DRAFT_STORE: dict[tuple[str, str], FactorDraft] = {}


def store_drafts(drafts: Sequence[FactorDraft]) -> None:
    """按 (tenant_id, draft_ref) 幂等登记草稿；同一引用不重复追加。"""
    for draft in drafts:
        _DRAFT_STORE[(draft.tenant_id, draft.draft_ref)] = draft


def get_drafts(
    tenant_id: str, *, candidate_ref: str | None = None
) -> tuple[FactorDraft, ...]:
    """草稿查询：仅返回本租户草稿；``as_of`` 过滤由调用方按表函数口径执行。"""
    return tuple(
        draft
        for (tenant, _), draft in _DRAFT_STORE.items()
        if tenant == tenant_id
        and (candidate_ref is None or draft.candidate_ref == candidate_ref)
    )


def clear_drafts() -> None:
    """测试隔离用：清空草稿索引；生产代码不调用。"""
    _DRAFT_STORE.clear()


__all__ = [
    "ADMISSION_FIELDS",
    "DRAFT_STATUS",
    "DRAFT_VERSION",
    "DRAFT_EVIDENCE_GRADE",
    "KNOWN_OPERATORS",
    "RECIPES",
    "OperatorRecipe",
    "DraftInput",
    "FactorDraft",
    "ManualRouting",
    "DraftRejection",
    "DraftBatchResult",
    "generate_draft",
    "generate_drafts",
    "store_drafts",
    "get_drafts",
    "clear_drafts",
]
