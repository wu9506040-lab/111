"""S-PIPE-T07 / A27+A29：效果预警与降级通知（append-only + 主动通知）。

权威源：8步流水线-设计.md §1.8（pipeline_demotion_alert 字段与约束）、§2 接口 13、
§8.1 两类通知边界；SDD规格-8步流水线.md A27/A29；需求评估-8步流水线-产品视角.md
§1.3 缺口一/二/三、§3 风险 3、§4.2 第 8 步降级透明。

硬约束：
- ``alert_type`` 只允许 效果预警 / 降级通知；``cause_class`` 只允许 因子失效 / 外部环境变化；
- 降级通知必须四条件全 true（与 ck_alert_demote_conditions 对齐），否则物理拒绝；
- 主动通知：每条告警带 ``notice_ref`` 且 ``notified=True``，不静默；
- 措辞对事不对人：复用 T03 ``assert_no_causal_language`` 拦因果词，并拦截
  「同意错了 / 你当初 / 责任在客户」等追责表达；区分因子失效与外部环境变化；
- append-only：只追加不更新；客户补业务说明后重新提交另写闭环记录，不覆盖原事件。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.services.pipeline.impact.impact_service import assert_no_causal_language
from backend.app.services.pipeline.shared.errors import (
    PIPE_DEMOTE_CONDITIONS_UNMET,
    PIPE_GATE_NOT_PASSED,
    PipelineError,
)
from backend.app.services.pipeline.shared.refs import deterministic_ref, new_event_id

ALERT_EFFECT_WARNING: Final = "效果预警"
ALERT_DEMOTION_NOTICE: Final = "降级通知"
VALID_ALERT_TYPES: Final[frozenset[str]] = frozenset(
    {ALERT_EFFECT_WARNING, ALERT_DEMOTION_NOTICE}
)

CAUSE_FACTOR_FAILURE: Final = "因子失效"
CAUSE_EXTERNAL_CHANGE: Final = "外部环境变化"
VALID_CAUSE_CLASSES: Final[frozenset[str]] = frozenset(
    {CAUSE_FACTOR_FAILURE, CAUSE_EXTERNAL_CHANGE}
)

WEEK4_THRESHOLD_PP: Final = 1.0

# 对事不对人：不暗示客户当初同意有误；同时不把相关性说成因果。
WEEK4_WARNING_TEMPLATE: Final = (
    "第4周效果预警：该因子在生效后的滚动4周跟踪里，WAPE 相对发布基线回升 {delta_pp:.1f} 个百分点，"
    "已触发关注阈值。系统继续观察后续评估窗，当前启用状态暂不调整。"
)
_RESUBMISSION_SENTENCE: Final = "如需补充业务说明，可补充说明后重新提交，系统据新证据重新评估。"
_NEUTRAL_SENTENCE: Final = "这是系统依据当时证据的自我纠偏，与当初的启用判断无关。"
_CAUSE_SENTENCES: Final[Mapping[str, str]] = {
    CAUSE_FACTOR_FAILURE: (
        "当时证据更支持因子本身与当前需求形态的匹配度下降（因子失效），"
        "可从跟踪证据引用复核。"
    ),
    CAUSE_EXTERNAL_CHANGE: (
        "当时证据更支持外部环境变化（如竞品、渠道或促销节奏变化）带来的影响，"
        "因子本身的证据仍可复核。"
    ),
}

# 追责类表达清单元由：只拒绝对人的判断，不评价当初的业务决策。
_BLAME_PATTERNS: Final[tuple[str, ...]] = (
    "同意错了",
    "同意失误",
    "当初同意导致",
    "客户同意有误",
    "客户责任",
    "你当初",
    "您的判断错误",
    "责任在客户",
    "客户判断失误",
)

_ALERT_STORE: dict[tuple[str, str, str], tuple[DemotionAlert, ...]] = {}
_RESUBMISSION_STORE: dict[str, tuple[BusinessResubmission, ...]] = {}


def assert_no_blame_wording(*texts: str | None) -> None:
    """因果词 + 追责表达物理拦截；措辞必须对事不对人。"""
    for text in texts:
        if text is None:
            continue
        assert_no_causal_language(text)
        for pattern in _BLAME_PATTERNS:
            if pattern in text:
                raise PipelineError(
                    PIPE_GATE_NOT_PASSED, f"降级告警措辞不得追责客户：命中 {pattern!r}"
                )


def classify_cause(
    *,
    external_event_ref: str | None = None,
    caliber_change_point: bool = False,
    group_inconsistent: bool = False,
) -> str:
    """依据当时证据区分「因子失效」与「外部环境变化」，不据此评价人。

    存在外部事件引用、口径变更点或群结构不一致 → 外部环境变化；否则 → 因子失效。
    """
    if external_event_ref or caliber_change_point or group_inconsistent:
        return CAUSE_EXTERNAL_CHANGE
    return CAUSE_FACTOR_FAILURE


@dataclass(frozen=True)
class DemotionAlert:
    """一条 ``pipeline_demotion_alert`` 记录（append-only，主动通知）。"""

    alert_id: str
    tenant_id: str
    feature_id: str
    version: str
    promote_ref: str
    week_index: int
    delta_pp: float | None
    ci_lower: float | None
    n_points: int
    conditions_met: Mapping[str, bool]
    alert_type: str
    cause_class: str
    notice_ref: str
    wording_ref: str
    event_ref: str
    as_of: datetime
    known_at: datetime
    business_known_at: datetime | None
    business_known_approval_ref: str | None
    occurred_at: datetime
    narrative: str
    notified: bool = True
    business_explanation_ref: str | None = None

    def as_dict(self) -> dict[str, object]:
        """字段顺序与 010_pipeline_tables.sql 的 pipeline_demotion_alert 对齐。"""
        return {
            "alert_id": self.alert_id,
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "version": self.version,
            "promote_ref": self.promote_ref,
            "week_index": self.week_index,
            "delta_pp": self.delta_pp,
            "ci_lower": self.ci_lower,
            "n_points": self.n_points,
            "conditions_met": dict(self.conditions_met),
            "alert_type": self.alert_type,
            "cause_class": self.cause_class,
            "notice_ref": self.notice_ref,
            "wording_ref": self.wording_ref,
            "event_ref": self.event_ref,
            "as_of": self.as_of.isoformat(),
            "known_at": self.known_at.isoformat(),
            "business_known_at": (
                self.business_known_at.isoformat() if self.business_known_at else None
            ),
            "business_known_approval_ref": self.business_known_approval_ref,
            "occurred_at": self.occurred_at.isoformat(),
            "narrative": self.narrative,
            "notified": self.notified,
            "business_explanation_ref": self.business_explanation_ref,
        }


def _require_aware(value: datetime | None, field: str) -> datetime:
    if value is None:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"{field} 必填，无默认值")
    if value.tzinfo is None or value.utcoffset() is None:
        raise PipelineError(PIPE_GATE_NOT_PASSED, f"{field} 必须为 aware datetime")
    return value


def _common_fields(
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    promote_ref: str,
    week_index: int,
    delta_pp: float | None,
    ci_lower: float | None,
    n_points: int,
    conditions_met: Mapping[str, bool],
    cause_class: str,
    as_of: datetime,
    known_at: datetime,
    occurred_at: datetime,
    narrative: str,
    tag: str,
    alert_type: str,
) -> DemotionAlert:
    """构造告警公共字段；notice_ref 非空且 notified=True 表达主动推送。"""
    if not tenant_id or not feature_id or not version or not promote_ref.strip():
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "tenant_id / feature_id / version / promote_ref 必填"
        )
    if not 1 <= week_index <= 8:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "week_index 限 1–8")
    if cause_class not in VALID_CAUSE_CLASSES:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "cause_class 只允许 因子失效 / 外部环境变化")
    assert_no_blame_wording(narrative)
    notice_ref = deterministic_ref("event", "notice", tag, feature_id, as_of.isoformat())
    return DemotionAlert(
        alert_id=new_event_id(),
        tenant_id=tenant_id,
        feature_id=feature_id,
        version=version,
        promote_ref=promote_ref,
        week_index=week_index,
        delta_pp=delta_pp,
        ci_lower=ci_lower,
        n_points=n_points,
        conditions_met=dict(conditions_met),
        alert_type=alert_type,
        cause_class=cause_class,
        notice_ref=notice_ref,
        wording_ref=deterministic_ref("evidence", "wording", tag, feature_id, as_of.isoformat()),
        event_ref=new_event_id(),
        as_of=_require_aware(as_of, "as_of"),
        known_at=_require_aware(known_at, "known_at"),
        business_known_at=None,
        business_known_approval_ref=None,
        occurred_at=_require_aware(occurred_at, "occurred_at"),
        narrative=narrative,
        notified=True,
    )


def create_effect_warning(
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    promote_ref: str,
    week_index: int,
    delta_pp: float,
    ci_lower: float | None,
    n_points: int,
    conditions_met: Mapping[str, bool],
    cause_class: str = CAUSE_FACTOR_FAILURE,
    as_of: datetime,
    known_at: datetime,
    occurred_at: datetime,
) -> DemotionAlert:
    """效果预警通用构造：只告警不降级，条件可含 false。"""
    alert = _common_fields(
        tenant_id=tenant_id,
        feature_id=feature_id,
        version=version,
        promote_ref=promote_ref,
        week_index=week_index,
        delta_pp=delta_pp,
        ci_lower=ci_lower,
        n_points=n_points,
        conditions_met=conditions_met,
        cause_class=cause_class,
        as_of=as_of,
        known_at=known_at,
        occurred_at=occurred_at,
        narrative=WEEK4_WARNING_TEMPLATE.format(delta_pp=delta_pp),
        tag=ALERT_EFFECT_WARNING,
        alert_type=ALERT_EFFECT_WARNING,
    )
    assert alert.alert_type == ALERT_EFFECT_WARNING
    return alert


def create_week4_warning(
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    promote_ref: str,
    rolling_delta_pp: float,
    ci_lower: float | None,
    n_points: int,
    conditions_met: Mapping[str, bool],
    cause_class: str = CAUSE_FACTOR_FAILURE,
    as_of: datetime,
    known_at: datetime,
    occurred_at: datetime,
) -> DemotionAlert:
    """第 4 周效果预警：滚动4周回升 ≥1pp 才发，只告警不降级。"""
    if rolling_delta_pp < WEEK4_THRESHOLD_PP:
        raise PipelineError(
            PIPE_DEMOTE_CONDITIONS_UNMET, "滚动4周回升未达1pp，不发效果预警"
        )
    return create_effect_warning(
        tenant_id=tenant_id,
        feature_id=feature_id,
        version=version,
        promote_ref=promote_ref,
        week_index=4,
        delta_pp=rolling_delta_pp,
        ci_lower=ci_lower,
        n_points=n_points,
        conditions_met=conditions_met,
        cause_class=cause_class,
        as_of=as_of,
        known_at=known_at,
        occurred_at=occurred_at,
    )


def create_demotion_notice(
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    promote_ref: str,
    week_index: int,
    delta_pp: float,
    ci_lower: float,
    n_points: int,
    conditions_met: Mapping[str, bool],
    cause_class: str,
    as_of: datetime,
    known_at: datetime,
    occurred_at: datetime,
) -> DemotionAlert:
    """第 8 周降级通知：四条件缺一物理拒绝，措辞对事不对人。"""
    if not all(conditions_met.values()) or not conditions_met:
        raise PipelineError(
            PIPE_DEMOTE_CONDITIONS_UNMET, "降级通知必须四条件同时成立，缺一不降级"
        )
    narrative = (
        f"降级通知：该因子在生效后跟踪中，连续2个评估窗 WAPE 相对发布基线回升 "
        f"{delta_pp:.1f} 个百分点，配对 bootstrap 置信区间下界 {ci_lower:.2f} 大于0，"
        f"样本量 {n_points} 达标，系统已按既定门槛将其移出预测输入。"
        f"{_NEUTRAL_SENTENCE}{_CAUSE_SENTENCES[cause_class]}{_RESUBMISSION_SENTENCE}"
    )
    alert = _common_fields(
        tenant_id=tenant_id,
        feature_id=feature_id,
        version=version,
        promote_ref=promote_ref,
        week_index=week_index,
        delta_pp=delta_pp,
        ci_lower=ci_lower,
        n_points=n_points,
        conditions_met=conditions_met,
        cause_class=cause_class,
        as_of=as_of,
        known_at=known_at,
        occurred_at=occurred_at,
        narrative=narrative,
        tag=ALERT_DEMOTION_NOTICE,
        alert_type=ALERT_DEMOTION_NOTICE,
    )
    assert alert.alert_type == ALERT_DEMOTION_NOTICE
    return alert


@dataclass(frozen=True)
class BusinessResubmission:
    """客户补业务说明后重新提交的闭环记录（append-only，不覆盖原告警）。"""

    resubmission_ref: str
    original_alert_id: str
    tenant_id: str
    feature_id: str
    business_explanation_ref: str
    as_of: datetime
    next_action: str = "系统据新证据重新评估，可走新版本 promote() 八门禁"

    def as_dict(self) -> dict[str, object]:
        return {
            "resubmission_ref": self.resubmission_ref,
            "original_alert_id": self.original_alert_id,
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "business_explanation_ref": self.business_explanation_ref,
            "as_of": self.as_of.isoformat(),
            "next_action": self.next_action,
        }


def append_alert(alert: DemotionAlert) -> DemotionAlert:
    """append-only 落事件：同 alert_id 重复追加物理拒绝。"""
    if alert.alert_type not in VALID_ALERT_TYPES:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "alert_type 只允许 效果预警 / 降级通知")
    if not alert.notice_ref or not alert.notified:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "主动通知必须携带 notice_ref 且 notified=True")
    key = (alert.tenant_id, alert.feature_id, alert.version)
    existing = _ALERT_STORE.get(key, ())
    if any(row.alert_id == alert.alert_id for row in existing):
        raise PipelineError(PIPE_GATE_NOT_PASSED, "同一告警事件已存在，降级事件表只追加不更新")
    _ALERT_STORE[key] = existing + (alert,)
    return alert


def get_alerts(
    tenant_id: str,
    feature_id: str | None = None,
    version: str | None = None,
    alert_type: str | None = None,
) -> tuple[DemotionAlert, ...]:
    """按租户 / 因子 / 类型查询；不修改任何历史告警。"""
    rows: list[DemotionAlert] = []
    for (tenant, feat, ver), items in _ALERT_STORE.items():
        if tenant != tenant_id:
            continue
        if feature_id is not None and feat != feature_id:
            continue
        if version is not None and ver != version:
            continue
        for item in items:
            if alert_type is not None and item.alert_type != alert_type:
                continue
            rows.append(item)
    return tuple(sorted(rows, key=lambda item: (item.as_of, item.week_index)))


def record_resubmission(
    original_alert_id: str,
    *,
    tenant_id: str,
    feature_id: str,
    business_explanation_ref: str,
    as_of: datetime,
) -> BusinessResubmission:
    """客户补业务说明后重新提交（闭环）；原告警不更新、不删除。"""
    if not business_explanation_ref.strip():
        raise PipelineError(PIPE_GATE_NOT_PASSED, "业务说明引用必填")
    originals = [
        alert
        for items in _ALERT_STORE.values()
        for alert in items
        if alert.alert_id == original_alert_id
    ]
    if not originals:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "原降级告警不存在，无法补充说明后重提")
    checked = _require_aware(as_of, "as_of")
    record = BusinessResubmission(
        resubmission_ref=new_event_id(),
        original_alert_id=original_alert_id,
        tenant_id=tenant_id,
        feature_id=feature_id,
        business_explanation_ref=business_explanation_ref,
        as_of=checked,
    )
    _RESUBMISSION_STORE[original_alert_id] = (
        _RESUBMISSION_STORE.get(original_alert_id, ()) + (record,)
    )
    return record


def get_resubmissions(original_alert_id: str) -> tuple[BusinessResubmission, ...]:
    return _RESUBMISSION_STORE.get(original_alert_id, ())


def clear_alerts() -> None:
    """仅供测试隔离；生产代码不得调用（告警事件只追加）。"""
    _ALERT_STORE.clear()
    _RESUBMISSION_STORE.clear()


__all__ = [
    "ALERT_EFFECT_WARNING",
    "ALERT_DEMOTION_NOTICE",
    "VALID_ALERT_TYPES",
    "CAUSE_FACTOR_FAILURE",
    "CAUSE_EXTERNAL_CHANGE",
    "VALID_CAUSE_CLASSES",
    "WEEK4_WARNING_TEMPLATE",
    "WEEK4_THRESHOLD_PP",
    "DemotionAlert",
    "BusinessResubmission",
    "assert_no_blame_wording",
    "classify_cause",
    "create_effect_warning",
    "create_week4_warning",
    "create_demotion_notice",
    "append_alert",
    "get_alerts",
    "record_resubmission",
    "get_resubmissions",
    "clear_alerts",
]
