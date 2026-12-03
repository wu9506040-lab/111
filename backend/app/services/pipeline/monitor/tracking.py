"""S-PIPE-T07 / A25-A26：8 周滚动原点 WAPE 跟踪（append-only）。

权威源：8步流水线-设计.md §1.7（pipeline_tracking_weekly 字段与约束意图）、
§2 接口 12、§3.1 生命周期状态机；SDD规格-8步流水线.md A25/A26；
需求评估-8步流水线-技术视角.md §2.3.1/§2.3.2；8步流水线-任务拆解.md §4 T07。

硬约束（与 010_pipeline_tables.sql 的 CHECK 逐条对齐）：
- ``week_index`` 限 1–8；``as_of`` 必填无默认且 aware；逐行复用 T01
  ``assert_known_at_batch`` 执行 ``known_at <= as_of`` 与 ``known_at <= origin`` 双断言；
- ``n_points < 400`` 或三口径符号翻转 → ``verdict=证据不足``，``wape`` 与 ``delta_pp``
  置空，不出点估计、不参与降级（ck_track_insufficient）；
- ``actual_basis`` 只允许 严格 / 还原 / 全量（ck_track_basis）；
- 跟踪起点绑定 T06 ``EffectiveState.promote_ref``（A25），只追加不覆盖历史周。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from backend.app.services.pipeline.shared.errors import (
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
)
from backend.app.services.pipeline.shared.known_at_assert import (
    KnownAtAssertionError,
    assert_known_at_batch,
)
from backend.app.services.pipeline.shared.refs import new_event_id
from backend.app.services.pipeline.shared.state_machine import (
    FACTOR_LIFECYCLE,
    LIFE_PUBLISHED,
    LIFE_TRACKING,
    VERDICT_INSUFFICIENT,
    VERDICT_PASS,
    assert_promote_ref,
)

MIN_TRACKING_POINTS: Final = 400
MAX_WEEK_INDEX: Final = 8
VALID_ACTUAL_BASES: Final[frozenset[str]] = frozenset({"严格", "还原", "全量"})
DEFAULT_EVIDENCE_GRADE: Final = "品类默认"

# (tenant_id, feature_id, version) → 追加的周记录；append-only，不覆盖历史。
_TRACKING_STORE: dict[tuple[str, str, str], tuple[TrackingWeek, ...]] = {}
_CONTEXT_STORE: dict[tuple[str, str, str], TrackingContext] = {}
_STATE_STORE: dict[tuple[str, str, str], str] = {}


def _require_aware(value: datetime | str | None, field: str) -> datetime:
    """``as_of`` 必填无默认且必须 aware；缺、naive 或非法字符串一律物理拒绝。"""
    if value is None:
        raise PipelineError(PIPE_KNOWN_AT_ASSERT, f"{field} 必填，无默认值")
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise PipelineError(PIPE_KNOWN_AT_ASSERT, f"{field} 不是合法时间串") from exc
    if not isinstance(value, datetime):
        raise PipelineError(PIPE_KNOWN_AT_ASSERT, f"{field} 类型非法")
    if value.tzinfo is None or value.utcoffset() is None:
        raise PipelineError(PIPE_KNOWN_AT_ASSERT, f"{field} 必须为 aware datetime")
    return value


@dataclass(frozen=True)
class TrackingContext:
    """跟踪上下文：起点与发布时点的 ``promote_ref`` 绑定（A25）。"""

    tenant_id: str
    feature_id: str
    version: str
    promote_ref: str
    baseline_wape: float
    tracking_start_as_of: datetime
    state: str = LIFE_TRACKING

    def as_dict(self) -> dict[str, object]:
        return {
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "version": self.version,
            "promote_ref": self.promote_ref,
            "baseline_wape": self.baseline_wape,
            "tracking_start_as_of": self.tracking_start_as_of.isoformat(),
            "state": self.state,
        }


def start_tracking(
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    promote_ref: str,
    baseline_wape: float,
    tracking_start_as_of: datetime,
) -> TrackingContext:
    """显式绑定跟踪起点：``promote_ref`` 非空且状态机 已发布 → 跟踪中。"""
    if not tenant_id or not feature_id or not version:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "tenant_id / feature_id / version 必填")
    assert_promote_ref(LIFE_PUBLISHED, promote_ref)
    started_at = _require_aware(tracking_start_as_of, "tracking_start_as_of")
    FACTOR_LIFECYCLE.assert_transition(LIFE_PUBLISHED, LIFE_TRACKING)
    context = TrackingContext(
        tenant_id=tenant_id,
        feature_id=feature_id,
        version=version,
        promote_ref=promote_ref,
        baseline_wape=baseline_wape,
        tracking_start_as_of=started_at,
    )
    key = (tenant_id, feature_id, version)
    _CONTEXT_STORE[key] = context
    _STATE_STORE[key] = LIFE_TRACKING
    _TRACKING_STORE.setdefault(key, ())
    return context


def start_tracking_from_effective(
    effective: object,
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    baseline_wape: float,
) -> TrackingContext:
    """从 T06 ``EffectiveState`` 取 ``promote_ref`` 绑定起点（A25，只读复用）。

    ``tracking_start_ref`` 必须与 ``promote_ref`` 一致；任何手写状态 / 伪造凭证
    都因属性缺失或状态机拒绝而无法绑定，不存在第二条跟踪起点。
    """
    state = getattr(effective, "state", None)
    promote_ref = getattr(effective, "promote_ref", None)
    tracking_start_ref = getattr(effective, "tracking_start_ref", None)
    if state != LIFE_PUBLISHED or not isinstance(promote_ref, str) or not promote_ref.strip():
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            "跟踪起点只能绑定 promote() 全绿后的「已发布 + promote_ref」",
        )
    if tracking_start_ref != promote_ref:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "tracking_start_ref 必须与 promote_ref 绑定一致"
        )
    if not tenant_id or not feature_id or not version:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "跟踪起点需显式传 tenant_id / feature_id / version"
        )
    as_of = getattr(effective, "as_of", None)
    return start_tracking(
        tenant_id=tenant_id,
        feature_id=feature_id,
        version=version,
        promote_ref=promote_ref,
        baseline_wape=baseline_wape,
        tracking_start_as_of=_require_aware(as_of, "as_of"),
    )


@dataclass(frozen=True)
class TrackingWeekInput:
    """单周原始输入：三时间字段 + 强制 as_of + 三口径标签。"""

    week_index: int
    wape: float | None
    ci_lower: float | None
    n_points: int
    actual_basis: str
    sample_ref: str
    as_of: datetime | None
    known_at: datetime
    occurred_at: datetime
    business_known_at: datetime | None = None
    business_known_approval_ref: str | None = None
    caliber_sign_flip: bool = False
    evidence_grade: str = DEFAULT_EVIDENCE_GRADE
    origin: datetime | None = None
    as_of_upper_bound: datetime | None = None


@dataclass(frozen=True)
class TrackingWeek:
    """一条 ``pipeline_tracking_weekly`` 记录（append-only）。"""

    track_id: str
    tenant_id: str
    feature_id: str
    version: str
    promote_ref: str
    week_index: int
    wape: float | None
    baseline_wape: float | None
    delta_pp: float | None
    ci_lower: float | None
    n_points: int
    actual_basis: str
    evidence_grade: str
    verdict: str
    sample_ref: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    business_known_at: datetime | None
    business_known_approval_ref: str | None
    caliber_change_point: bool = False

    @property
    def evaluable(self) -> bool:
        """证据充分且未口径翻转，才参与降级判定。"""
        return self.verdict == VERDICT_PASS and self.delta_pp is not None

    def as_dict(self) -> dict[str, object]:
        """字段顺序与 010_pipeline_tables.sql 的 pipeline_tracking_weekly 对齐。"""
        return {
            "track_id": self.track_id,
            "tenant_id": self.tenant_id,
            "feature_id": self.feature_id,
            "version": self.version,
            "promote_ref": self.promote_ref,
            "week_index": self.week_index,
            "wape": self.wape,
            "baseline_wape": self.baseline_wape,
            "delta_pp": self.delta_pp,
            "ci_lower": self.ci_lower,
            "n_points": self.n_points,
            "actual_basis": self.actual_basis,
            "evidence_grade": self.evidence_grade,
            "verdict": self.verdict,
            "sample_ref": self.sample_ref,
            "as_of": self.as_of.isoformat(),
            "known_at": self.known_at.isoformat(),
            "business_known_at": (
                self.business_known_at.isoformat() if self.business_known_at else None
            ),
            "business_known_approval_ref": self.business_known_approval_ref,
            "occurred_at": self.occurred_at.isoformat(),
            "caliber_change_point": self.caliber_change_point,
        }


def _assert_row_known_at(inp: TrackingWeekInput, as_of: datetime) -> None:
    """取数前逐行双断言；失败整批拒绝，零部分结果。"""
    row: dict[str, object] = {
        "ref": inp.sample_ref,
        "known_at": inp.known_at,
        "occurred_at": inp.occurred_at,
    }
    try:
        assert_known_at_batch(
            [row],
            as_of=as_of,
            origin=inp.origin or as_of,
            as_of_upper_bound=inp.as_of_upper_bound,
        )
    except KnownAtAssertionError as exc:
        raise PipelineError(exc.code, exc.message) from exc


def record_week(context: TrackingContext, inp: TrackingWeekInput) -> TrackingWeek:
    """追加一条周记录：证据不足不出点估计，同一周不覆盖。"""
    if not isinstance(inp.week_index, int) or not 1 <= inp.week_index <= MAX_WEEK_INDEX:
        raise PipelineError(PIPE_EVIDENCE_INSUFFICIENT, "week_index 限 1–8")
    if inp.actual_basis not in VALID_ACTUAL_BASES:
        raise PipelineError(PIPE_EVIDENCE_INSUFFICIENT, "actual_basis 只允许 严格 / 还原 / 全量")
    if inp.n_points < 0:
        raise PipelineError(PIPE_EVIDENCE_INSUFFICIENT, "n_points 不能为负")
    if inp.business_known_at is not None:
        if not (inp.business_known_approval_ref or "").strip():
            raise PipelineError(
                PIPE_EVIDENCE_INSUFFICIENT, "business_known_at 非空必须携带审批引用"
            )
        if inp.business_known_at > inp.known_at:
            raise PipelineError(
                PIPE_EVIDENCE_INSUFFICIENT, "business_known_at 不得晚于 known_at"
            )

    as_of = _require_aware(inp.as_of, "as_of")
    _assert_row_known_at(inp, as_of)

    key = (context.tenant_id, context.feature_id, context.version)
    existing = _TRACKING_STORE.get(key, ())
    if any(
        row.promote_ref == context.promote_ref and row.week_index == inp.week_index
        for row in existing
    ):
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "同一 promote_ref 的同周记录已存在，跟踪表只追加不覆盖"
        )

    insufficient = inp.n_points < MIN_TRACKING_POINTS or inp.caliber_sign_flip
    if insufficient:
        wape: float | None = None
        delta_pp: float | None = None
        ci_lower: float | None = None
        baseline: float | None = None
    else:
        if inp.wape is None:
            raise PipelineError(PIPE_EVIDENCE_INSUFFICIENT, "证据充分时 wape 必填")
        wape = inp.wape
        baseline = context.baseline_wape
        delta_pp = round((wape - baseline) * 100.0, 6)
        ci_lower = inp.ci_lower

    week = TrackingWeek(
        track_id=new_event_id(),
        tenant_id=context.tenant_id,
        feature_id=context.feature_id,
        version=context.version,
        promote_ref=context.promote_ref,
        week_index=inp.week_index,
        wape=wape,
        baseline_wape=baseline,
        delta_pp=delta_pp,
        ci_lower=ci_lower,
        n_points=inp.n_points,
        actual_basis=inp.actual_basis,
        evidence_grade=inp.evidence_grade,
        verdict=VERDICT_INSUFFICIENT if insufficient else VERDICT_PASS,
        sample_ref=inp.sample_ref,
        as_of=as_of,
        known_at=inp.known_at,
        occurred_at=inp.occurred_at,
        business_known_at=inp.business_known_at,
        business_known_approval_ref=inp.business_known_approval_ref,
        caliber_change_point=inp.caliber_sign_flip,
    )
    _TRACKING_STORE[key] = existing + (week,)
    return week


def get_weeks(tenant_id: str, feature_id: str, version: str) -> tuple[TrackingWeek, ...]:
    """按周次返回该因子版本的全部跟踪记录（历史完整保留）。"""
    return tuple(
        sorted(
            _TRACKING_STORE.get((tenant_id, feature_id, version), ()),
            key=lambda row: row.week_index,
        )
    )


def get_week(
    tenant_id: str, feature_id: str, version: str, week_index: int
) -> TrackingWeek | None:
    for row in get_weeks(tenant_id, feature_id, version):
        if row.week_index == week_index:
            return row
    return None


def get_context(tenant_id: str, feature_id: str, version: str) -> TrackingContext | None:
    return _CONTEXT_STORE.get((tenant_id, feature_id, version))


def set_monitor_state(tenant_id: str, feature_id: str, version: str, state: str) -> None:
    """仅供 demotion 状态跃迁同步当前监控态；不改写任何历史周记录。"""
    FACTOR_LIFECYCLE.assert_transition(
        _STATE_STORE.get((tenant_id, feature_id, version), LIFE_TRACKING), state
    )
    _STATE_STORE[(tenant_id, feature_id, version)] = state


def get_monitor_state(tenant_id: str, feature_id: str, version: str) -> str:
    return _STATE_STORE.get((tenant_id, feature_id, version), LIFE_TRACKING)


def rolling_delta_pp(weeks: Sequence[TrackingWeek], window: int = 4) -> float | None:
    """滚动 ``window`` 周 WAPE 回升百分点均值；证据不足周不参与。"""
    usable: list[float] = []
    for row in weeks[-window:]:
        if row.delta_pp is not None and row.verdict == VERDICT_PASS:
            usable.append(row.delta_pp)
    if not usable:
        return None
    return sum(usable) / len(usable)


def clear_tracking() -> None:
    """仅供测试隔离；生产代码不得调用（跟踪记录只追加）。"""
    _TRACKING_STORE.clear()
    _CONTEXT_STORE.clear()
    _STATE_STORE.clear()


__all__ = [
    "MIN_TRACKING_POINTS",
    "MAX_WEEK_INDEX",
    "VALID_ACTUAL_BASES",
    "TrackingContext",
    "TrackingWeekInput",
    "TrackingWeek",
    "start_tracking",
    "start_tracking_from_effective",
    "record_week",
    "get_weeks",
    "get_week",
    "get_context",
    "set_monitor_state",
    "get_monitor_state",
    "rolling_delta_pp",
    "clear_tracking",
]
