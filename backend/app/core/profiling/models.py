"""T02 清洗域数据模型（后端 Pydantic 契约，前端 TS 类型与之对齐）。

承重墙字段全部强类型，禁止用 `Any` 逃逸：
- 还原值必带误差区间 + 规则版本 + 证据等级（永不为"实证"）；
- 促销 lift 必带证据等级，有对照组必须带 evidence_ref；
- 三口径 `ActualBasisTriple` 缺一栏即在模型层拒绝。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.app.core.profiling.error_codes import (
    ACTUAL_BASIS_INCOMPLETE,
    ACTUAL_ERROR_INTERVAL_MISSING,
    ACTUAL_POLLUTION_UNLABELED,
    CleaningError,
)

EvidenceGrade = Literal["实证", "品类默认", "人工假设"]
Verdict = Literal["通过", "不通过", "证据不足"]
QualityFlag = Literal["实测", "派生", "估算", "填补"]
RestoreGrade = Literal["品类默认", "人工假设"]

# 全局固定口径：结果三态、证据三档（架构与编码约定 §2 / §3.2）
VERDICTS: tuple[Verdict, ...] = ("通过", "不通过", "证据不足")
EVIDENCE_GRADES: tuple[EvidenceGrade, ...] = ("实证", "品类默认", "人工假设")


class RawRow(BaseModel):
    """34 列临时输入行（未清洗）。其余列由 extra 原样保留，不丢字段。"""

    model_config = ConfigDict(extra="allow")

    row_no: int = 0
    product_id: str
    occurred_at: date
    known_at: date
    business_known_at: date | None = None
    business_known_approval_ref: str | None = None
    business_known_source: str | None = None
    sale_amount: float
    stock_hour6_22_cnt: int = 0
    is_stockout: int = 0
    discount: float = 1.0
    is_promo: int = 0
    holiday_flag: int = 0
    activity_flag: int = 0
    unit: str = "件"
    version_seq: int = 1
    sales_channel: str = "offline"
    list_price: float | None = None
    actual_price: float | None = None
    unit_cost: float | None = None
    gross_margin: float | None = None
    channel_grade: str = "模拟"
    price_cost_grade: str = "模拟"
    known_at_grade: str = "模拟"
    business_known_grade: str = "模拟"
    real_fields: str = ""
    structural_break: bool = False


class RestorationResult(BaseModel):
    """F03 缺货还原结果：只给区间，不给可当真值的精确点。

    `point_estimate` 仅供服务层内部聚合计算，前端 `RestorationCompare`
    不渲染该字段，渲染的是 `[interval_low, interval_high]`。
    """

    observed_value: float
    interval_low: float
    interval_high: float
    point_estimate: float
    rule_version: str
    evidence_grade: RestoreGrade
    evidence_note: str = "敏感性区间：情景假设、不可证伪；真实缺货日真值天然观测不到"
    estimated_from_id: str
    is_scenario: bool = True
    sample_size: int

    @model_validator(mode="after")
    def interval_must_contain_estimate(self) -> RestorationResult:
        """区间必须为正且包含内部点估计（施工图纸 §3.3.2 决策 23）。"""
        if self.interval_low <= 0 or self.interval_low > self.interval_high:
            raise CleaningError(
                ACTUAL_ERROR_INTERVAL_MISSING,
                "缺货还原必须给出合法的敏感性区间 [low, high]，low > 0 且 low <= high",
            )
        if not self.interval_low <= self.point_estimate <= self.interval_high:
            raise CleaningError(
                ACTUAL_ERROR_INTERVAL_MISSING,
                "缺货还原点估计必须落在敏感性区间内",
            )
        if str(self.evidence_grade) == "实证":
            raise CleaningError(
                ACTUAL_ERROR_INTERVAL_MISSING,
                "还原口径证据等级只能为品类默认/人工假设，永不标实证（§7.6）",
            )
        return self


class PromoStripResult(BaseModel):
    """F04 促销剥离结果：lift 必带证据等级与对照情况。"""

    observed_value: float
    baseline_value: float
    lift: float
    lift_evidence_grade: EvidenceGrade
    evidence_ref: str | None = None
    evidence_note: str
    has_control_group: bool
    rule_version: str

    @model_validator(mode="after")
    def empirical_lift_needs_ref(self) -> PromoStripResult:
        """标"实证"的 lift 必须带 evidence_ref；无对照组必须标情景假设。"""
        if self.lift_evidence_grade == "实证" and not self.evidence_ref:
            raise CleaningError(
                ACTUAL_POLLUTION_UNLABELED,
                "lift 标为实证但缺 evidence_ref（§7.7 证据引用强制）",
            )
        if not self.has_control_group and "情景假设" not in self.evidence_note:
            raise CleaningError(
                ACTUAL_POLLUTION_UNLABELED,
                "无对照组的促销剥离必须标注情景假设、不可证伪",
            )
        return self


class CorrectionEntry(BaseModel):
    """清洗更正台账六要素（施工图纸 §3.3.1）。"""

    original_value: float
    new_value: float
    rule_version: str
    operator: str
    changed_at: str
    reason: str


class CleanRecord(BaseModel):
    """12 步清洗后的标准事实行（单条）。"""

    model_config = ConfigDict(extra="allow")

    row_no: int
    batch_id: str
    product_id: str
    entity_key: str
    occurred_at: date
    known_at: date
    business_known_at: date | None = None
    value: float
    status: str
    quality_flag: QualityFlag
    is_stockout: bool
    is_promo: bool
    discount: float
    unit: str
    year_week: str
    mapping_version: str
    cleaning_rule_version: str
    source_ref: str
    outlier_flag: bool = False
    structural_break: bool = False
    restoration: RestorationResult | None = None
    promo_strip: PromoStripResult | None = None
    corrections: list[CorrectionEntry] = Field(default_factory=list)


class CleaningStep(BaseModel):
    """DAG 的一步：顺序由 `index` 固定，不可由请求方调整。"""

    index: int
    key: str
    name: str
    description: str


class CleaningStepLog(BaseModel):
    """单步执行留痕，供血缘与更正台账使用。"""

    index: int
    key: str
    name: str
    rows_in: int
    rows_out: int
    detail: str


class CleaningRunResult(BaseModel):
    """一次清洗 DAG 的完整输出。"""

    batch_id: str
    rule_version: str
    mapping_version: str
    records: list[CleanRecord]
    step_logs: list[CleaningStepLog]
    lineage: list[str]
    strict_days: int
    stockout_days: int
    promo_days: int


class RuleVersions(BaseModel):
    """三口径关联的四个规则版本（施工图纸 §7.4.2）。"""

    restore: str
    comparability: str
    cleaning: str
    mapping: str


class ActualBasisResult(BaseModel):
    """单一口径结果：必带 verdict + n_points，各口径的专属字段不可缺。"""

    value: float
    verdict: Verdict
    n_points: int
    coverage_rate: float | None = None
    error_interval: tuple[float, float] | None = None
    rule_version: str | None = None
    pollution_rate: float | None = None
    pollution_codes: list[str] = Field(default_factory=list)
    note: str = ""


class ActualBasisTriple(BaseModel):
    """W9 三口径同屏契约：严格 / 还原 / 全量缺一即拒。"""

    strict: ActualBasisResult
    restored: ActualBasisResult
    full: ActualBasisResult
    actual_rule_versions: RuleVersions
    disclaimer: str = "三套实际值口径同时呈现，单一口径不得单独作为达标依据"

    @model_validator(mode="after")
    def all_three_present(self) -> ActualBasisTriple:
        """三栏齐全 + 还原区间 + 全量污染标注，缺一 fail-closed。"""
        for name in ("strict", "restored", "full"):
            if getattr(self, name) is None:
                raise CleaningError(ACTUAL_BASIS_INCOMPLETE, f"三口径缺栏：{name}")
        if self.strict.coverage_rate is None:
            raise CleaningError(ACTUAL_BASIS_INCOMPLETE, "严格口径缺覆盖率标注")
        if self.restored.error_interval is None:
            raise CleaningError(ACTUAL_ERROR_INTERVAL_MISSING, "还原口径缺误差区间")
        if self.full.pollution_rate is None:
            raise CleaningError(ACTUAL_POLLUTION_UNLABELED, "全量口径缺污染标注")
        return self


class BatchRecord(BaseModel):
    """F01 接入批次：批次号为全部追溯的根。"""

    batch_id: str
    sha256: str
    row_count: int
    source_type: str
    source_ref: str
    status: str
    ingested_at: datetime
    expected_schema_version: str
    evidence_grades: dict[str, str]
    real_fields: list[str]
    mapping_version: str = "mapping-1.0.0"
    cleaning_rule_version: str = "clean-1.0.0"


class MappingSuggestion(BaseModel):
    """F06 语义映射建议：AI 只起草，人工确认才生效（决策 26）。"""

    source_field: str
    target_entity: str
    transform: str
    confidence: float
    rule_version: str
    status: Literal["proposed", "confirmed"] = "proposed"
    confirm_by: str | None = None
    evidence_ref: str | None = None
    diff: str = ""


class LineageNode(BaseModel):
    """八级血缘链中的一级。"""

    stage: str
    ref_id: str
    version: str
    timestamp: str


class LineageChain(BaseModel):
    """八级血缘链结果；任一级缺失 `complete=false` 判不通过。"""

    chain: list[LineageNode]
    complete: bool
