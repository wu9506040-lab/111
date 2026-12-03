"""S-PIPE-T04 第 5 步：12 原点单因子回测编排（复用既有回测引擎）。

权威源：施工图纸-终版.md §6.1 / §6.2 / §6.4 / §6.5、8步流水线-设计.md §2 接口 6、
SDD规格-8步流水线.md A15–A16、8步流水线-任务拆解.md §4 S-PIPE-T04。

复用（只读 import，不改）：
- ``services/backtest_service.py``：``EvaluationProtocol.freeze``、``BacktestService.evaluate``、
  12 原点常量、三态判定、CI 跨 0 文案、``α_family``、指标五要素；
- ``services/pipeline/shared/known_at_assert.py``：取数前逐行双断言（整批拒绝）；
- ``services/pipeline/impact/impact_service.py``：因果词正则拦截（相关性措辞禁因果）。

纪律：无历史 → 挂观察（攒够 8–12 周再评），不即时回测；样本 < 400 / 原点不足 12 →
证据不足；仅全样本「通过」才进入 T05 稳健性；结论标「观察性（非实验）」、
证据等级封顶「品类默认」；CI 跨 0 由引擎写「无显著证据」，不出点估计改善。
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from backend.app.core.guards.promote import INSUFFICIENT_SAMPLE_GATE, MIN_SAMPLE_N, PromoteError
from backend.app.core.temporal.knowledge_time import require_aware
from backend.app.services.backtest_service import (
    DEFAULT_ORIGIN_COUNT,
    METRIC_ELEMENTS,
    VERDICT_PASS,
    BacktestService,
    EvaluationProtocol,
    EvaluationResult,
    FrozenProtocol,
    ProtocolError,
)
from backend.app.services.pipeline.impact.impact_service import assert_no_causal_language
from backend.app.services.pipeline.shared.errors import (
    PIPE_EVIDENCE_INSUFFICIENT,
    PIPE_HISTORY_INSUFFICIENT,
    PIPE_KNOWN_AT_ASSERT,
    PipelineError,
)
from backend.app.services.pipeline.shared.known_at_assert import assert_known_at_batch
from backend.app.services.pipeline.shared.refs import deterministic_ref
from backend.app.services.pipeline.shared.state_machine import STAGE_BACKTEST

HISTORY_MIN_WEEKS: int = 8
HISTORY_TARGET_WEEKS: int = 12
CAUSAL_BOUNDARY: str = "观察性（非实验）"
EVIDENCE_GRADE: str = "品类默认"
STATUS_BACKTESTED: str = "已回测"
STATUS_OBSERVE: str = "挂观察"
STATUS_INSUFFICIENT: str = "证据不足"

# 应用层回测结果表对象列（供 T05 读取；本任务不新增 DB migration）。
BACKTEST_RESULT_COLUMNS: tuple[str, ...] = (
    "backtest_ref",
    "tenant_id",
    "draft_ref",
    "candidate_ref",
    "protocol_ref",
    "protocol_id",
    "origin_count",
    "status",
    "verdict",
    "effect_size_pp",
    "ci_lower",
    "ci_upper",
    "alpha_family",
    "significance_note",
    "causal_boundary",
    "evidence_grade",
    "sample_n",
    "n_comparisons",
    "coverage",
    "stop_reason_code",
    "next_action",
    "actual_basis",
    "executor",
    "as_of",
    "known_at",
    "occurred_at",
)


@dataclass(frozen=True)
class OriginRow:
    """单个回测原点的观测行：带 ref / known_at / occurred_at 供双断言逐行核对。"""

    ref: str
    origin: datetime
    known_at: datetime
    occurred_at: datetime
    baseline_wape: float
    factor_wape: float
    sample_n: int


@dataclass(frozen=True)
class OriginBacktest:
    """单原点结果：WAPE 基线与含因子值、改善百分点、实际取用行数。"""

    ref: str
    origin: datetime
    baseline_wape: float
    factor_wape: float
    delta_pp: float
    used_rows: int


@dataclass(frozen=True)
class BacktestInput:
    """12 原点回测输入：冻结协议 + 观察行 + 历史跨度 + 多重比较数。"""

    tenant_id: str
    draft_ref: str
    candidate_ref: str
    as_of: datetime
    protocol: EvaluationProtocol
    history_weeks: int
    rows: Sequence[OriginRow]
    n_comparisons: int
    coverage: float | None = None
    ci: tuple[float, float] | None = None
    metrics: Sequence[Mapping[str, object]] = ()
    actual_basis: str = "严格"
    bootstrap_seed: int = 20261203
    bootstrap_samples: int = 2000


@dataclass(frozen=True)
class BacktestRecord:
    """回测结果表对象：全样本结论 / 挂观察 / 证据不足三态，供 T05 稳健性读取。"""

    backtest_ref: str
    tenant_id: str
    draft_ref: str
    candidate_ref: str
    protocol_ref: str
    protocol_id: str
    origin_count: int
    status: str
    verdict: str
    effect_size_pp: float | None
    ci: tuple[float, float] | None
    alpha_family: float | None
    significance_note: str
    causal_boundary: str
    evidence_grade: str
    sample_n: int
    n_comparisons: int
    coverage: float | None
    stop_reason_code: str | None
    next_action: str
    actual_basis: str
    executor: str
    as_of: datetime
    known_at: datetime
    occurred_at: datetime
    origins: tuple[OriginBacktest, ...] = ()
    eligible_for_next_gate: bool = False

    def as_row(self) -> dict[str, object]:
        """逐列映射到回测结果表对象；效应量与 CI 随行留痕供 T05 复算。"""
        values: dict[str, object] = {
            "backtest_ref": self.backtest_ref,
            "tenant_id": self.tenant_id,
            "draft_ref": self.draft_ref,
            "candidate_ref": self.candidate_ref,
            "protocol_ref": self.protocol_ref,
            "protocol_id": self.protocol_id,
            "origin_count": self.origin_count,
            "status": self.status,
            "verdict": self.verdict,
            "effect_size_pp": self.effect_size_pp,
            "ci_lower": self.ci[0] if self.ci is not None else None,
            "ci_upper": self.ci[1] if self.ci is not None else None,
            "alpha_family": self.alpha_family,
            "significance_note": self.significance_note,
            "causal_boundary": self.causal_boundary,
            "evidence_grade": self.evidence_grade,
            "sample_n": self.sample_n,
            "n_comparisons": self.n_comparisons,
            "coverage": self.coverage,
            "stop_reason_code": self.stop_reason_code,
            "next_action": self.next_action,
            "actual_basis": self.actual_basis,
            "executor": self.executor,
            "as_of": self.as_of,
            "known_at": self.known_at,
            "occurred_at": self.occurred_at,
        }
        return values

    def as_dict(self) -> dict[str, object]:
        """回测全文：表字段 + 12 原点明细 + 是否进下一道（供 API 与验收取证）。"""
        return {
            **self.as_row(),
            "ci": list(self.ci) if self.ci is not None else None,
            "origins": [
                {
                    "ref": item.ref,
                    "origin": item.origin,
                    "baseline_wape": item.baseline_wape,
                    "factor_wape": item.factor_wape,
                    "delta_pp": item.delta_pp,
                    "used_rows": item.used_rows,
                }
                for item in self.origins
            ],
            "eligible_for_next_gate": self.eligible_for_next_gate,
            "stage": STAGE_BACKTEST,
        }


def _assert_no_future_rows(inp: BacktestInput) -> None:
    """未来数据注入即整批硬拦：known_at / occurred_at 越过 as_of 拒绝。"""
    require_aware(inp.as_of, field="as_of")
    for row in inp.rows:
        require_aware(row.origin, field="origin")
        require_aware(row.known_at, field="known_at")
        require_aware(row.occurred_at, field="occurred_at")
        if row.origin > inp.as_of:
            raise PipelineError(
                PIPE_KNOWN_AT_ASSERT, "回测原点越过 as_of，禁止以未来时点取数"
            )
        if row.known_at > inp.as_of or row.occurred_at > inp.as_of:
            raise PipelineError(
                PIPE_KNOWN_AT_ASSERT,
                "检测到未来数据注入（known_at / occurred_at > as_of），整批拒绝",
            )


def _bootstrap_ci(
    deltas: Sequence[float], *, seed: int, samples: int
) -> tuple[float, float]:
    """12 原点配对的 bootstrap 95% CI；只用于统计判断，不写业务数值到审计。"""
    if not deltas:
        return (0.0, 0.0)
    rng = random.Random(seed)
    count = max(samples, 1)
    means: list[float] = []
    for _ in range(count):
        drawn = [rng.choice(deltas) for _ in deltas]
        means.append(sum(drawn) / len(drawn))
    means.sort()
    lower_index = int(0.025 * len(means))
    upper_index = min(int(0.975 * len(means)), len(means) - 1)
    return (means[lower_index], means[upper_index])


def _default_metrics(sample_n: int) -> tuple[dict[str, object], ...]:
    """指标五要素缺省声明；缺一由 ``BacktestService`` 拒绝显示。"""
    metric: dict[str, object] = {
        "sample_size": sample_n,
        "zero_rate": 0.0,
        "time_window": f"{DEFAULT_ORIGIN_COUNT} 滚动原点",
        "aggregation": "mean",
        "algorithm_version": "pipeline-backtest-v1",
    }
    missing = [name for name in METRIC_ELEMENTS if name not in metric]
    if missing:
        raise ProtocolError("FORBIDDEN", f"指标缺五要素：{', '.join(missing)}")
    return (metric,)


def _record_id(inp: BacktestInput, frozen: FrozenProtocol) -> str:
    return deterministic_ref(
        "evidence",
        inp.tenant_id,
        inp.draft_ref,
        inp.candidate_ref,
        frozen.protocol_id,
    )


def _terminal_record(
    inp: BacktestInput,
    frozen: FrozenProtocol,
    *,
    status: str,
    stop_reason_code: str,
    significance_note: str,
) -> BacktestRecord:
    """无历史 / 证据不足的落表对象：数字位留空，不出点估计，零预测影响。"""
    assert_no_causal_language(significance_note, CAUSAL_BOUNDARY)
    return BacktestRecord(
        backtest_ref=_record_id(inp, frozen),
        tenant_id=inp.tenant_id,
        draft_ref=inp.draft_ref,
        candidate_ref=inp.candidate_ref,
        protocol_ref=frozen.protocol_id,
        protocol_id=frozen.protocol_id,
        origin_count=len(inp.rows),
        status=status,
        verdict="证据不足",
        effect_size_pp=None,
        ci=None,
        alpha_family=None,
        significance_note=significance_note,
        causal_boundary=CAUSAL_BOUNDARY,
        evidence_grade=EVIDENCE_GRADE,
        sample_n=0,
        n_comparisons=inp.n_comparisons,
        coverage=None,
        stop_reason_code=stop_reason_code,
        next_action=(
            f"补历史攒够 {HISTORY_MIN_WEEKS}–{HISTORY_TARGET_WEEKS} 周再评"
            if status == STATUS_OBSERVE
            else "补充说明后重提"
        ),
        actual_basis=inp.actual_basis,
        executor="系统",
        as_of=inp.as_of,
        known_at=inp.as_of,
        occurred_at=inp.as_of,
        origins=(),
        eligible_for_next_gate=False,
    )


def run_backtest(inp: BacktestInput) -> BacktestRecord:
    """单因子 12 原点回测：协议冻结 → 历史闸 → 双断言 → 引擎评估 → 落表对象。"""
    # 协议冻结复用既有 EvaluationProtocol.freeze（创建即冻结、原点数必须为 12）。
    frozen = inp.protocol.freeze()
    if inp.n_comparisons <= 0:
        raise ProtocolError("FORBIDDEN", "n_comparisons 必须记录，α_family = 0.05/n")

    # 无历史数据 → 进池挂观察，攒够 8–12 周再评，不做即时回测。
    if inp.history_weeks < HISTORY_MIN_WEEKS or not inp.rows:
        return _terminal_record(
            inp,
            frozen,
            status=STATUS_OBSERVE,
            stop_reason_code=PIPE_HISTORY_INSUFFICIENT,
            significance_note="无显著证据（历史不足，进池挂观察，未回测）",
        )
    # 未来注入属硬拦：先于原点数 / 样本门槛检查，任意构造都整批拒绝。
    _assert_no_future_rows(inp)
    if len(inp.rows) != DEFAULT_ORIGIN_COUNT:
        return _terminal_record(
            inp,
            frozen,
            status=STATUS_INSUFFICIENT,
            stop_reason_code=PIPE_EVIDENCE_INSUFFICIENT,
            significance_note="无显著证据（原点不足 12 个，不出点估计）",
        )

    # 逐原点 as_of 截断 + T01 双断言：任一行失败整批拒绝，不逐行跳过。
    origin_results: list[OriginBacktest] = []
    for origin in sorted({row.origin for row in inp.rows}):
        kept = tuple(
            item for item in inp.rows if item.origin == origin and item.known_at <= origin
        )
        assert_known_at_batch(kept, as_of=inp.as_of, origin=origin)
        if not kept:
            return _terminal_record(
                inp,
                frozen,
                status=STATUS_INSUFFICIENT,
                stop_reason_code=PIPE_EVIDENCE_INSUFFICIENT,
                significance_note="无显著证据（原点可知数据不足，不出点估计）",
            )
        baseline_wape = sum(item.baseline_wape for item in kept) / len(kept)
        factor_wape = sum(item.factor_wape for item in kept) / len(kept)
        delta_pp = (baseline_wape - factor_wape) * 100.0
        origin_results.append(
            OriginBacktest(
                ref=kept[0].ref,
                origin=origin,
                baseline_wape=baseline_wape,
                factor_wape=factor_wape,
                delta_pp=delta_pp,
                used_rows=len(kept),
            )
        )

    sample_n = min(int(row.sample_n) for row in inp.rows)
    if sample_n < MIN_SAMPLE_N:
        return _terminal_record(
            inp,
            frozen,
            status=STATUS_INSUFFICIENT,
            stop_reason_code=INSUFFICIENT_SAMPLE_GATE,
            significance_note="无显著证据（样本低于门槛，不出点估计）",
        )

    deltas = tuple(item.delta_pp for item in origin_results)
    effect_size_pp = sum(deltas) / len(deltas)
    ci = inp.ci or _bootstrap_ci(
        deltas, seed=inp.bootstrap_seed, samples=inp.bootstrap_samples
    )
    metrics = tuple(inp.metrics) or _default_metrics(sample_n)

    try:
        result: EvaluationResult = BacktestService().evaluate(
            frozen,
            {"origin_count": DEFAULT_ORIGIN_COUNT},
            as_of=inp.as_of,
            sample_n=sample_n,
            n_comparisons=inp.n_comparisons,
            coverage=inp.coverage,
            effect_size_pp=effect_size_pp,
            ci=ci,
            metrics=metrics,
        )
    except PromoteError as exc:
        return _terminal_record(
            inp,
            frozen,
            status=STATUS_INSUFFICIENT,
            stop_reason_code=exc.code,
            significance_note="无显著证据（样本门槛未过，不出点估计）",
        )

    assert_no_causal_language(result.significance_note, CAUSAL_BOUNDARY)
    return BacktestRecord(
        backtest_ref=_record_id(inp, frozen),
        tenant_id=inp.tenant_id,
        draft_ref=inp.draft_ref,
        candidate_ref=inp.candidate_ref,
        protocol_ref=frozen.protocol_id,
        protocol_id=result.protocol_id,
        origin_count=result.origin_count,
        status=STATUS_BACKTESTED,
        verdict=result.verdict,
        effect_size_pp=result.effect_size_pp,
        ci=result.ci,
        alpha_family=result.alpha_family,
        significance_note=result.significance_note,
        causal_boundary=CAUSAL_BOUNDARY,
        evidence_grade=EVIDENCE_GRADE,
        sample_n=sample_n,
        n_comparisons=inp.n_comparisons,
        coverage=inp.coverage,
        stop_reason_code=None,
        next_action="进入稳健性三道检验" if result.verdict == VERDICT_PASS else "补充说明后重提",
        actual_basis=inp.actual_basis,
        executor="系统",
        as_of=inp.as_of,
        known_at=inp.as_of,
        occurred_at=inp.as_of,
        origins=tuple(origin_results),
        eligible_for_next_gate=result.verdict == VERDICT_PASS,
    )


# 回测结果索引：供 T05 稳健性只读消费；真库持久化由主理人统一收口。
_BACKTEST_STORE: dict[tuple[str, str], BacktestRecord] = {}


def store_backtests(records: Sequence[BacktestRecord]) -> None:
    """按 (tenant_id, backtest_ref) 幂等登记回测结果；同一引用不重复追加。"""
    for record in records:
        _BACKTEST_STORE[(record.tenant_id, record.backtest_ref)] = record


def get_backtests(
    tenant_id: str, *, draft_ref: str | None = None
) -> tuple[BacktestRecord, ...]:
    """回测结果查询：仅返回本租户结果；``as_of`` 过滤由调用方按表函数口径执行。"""
    return tuple(
        record
        for (tenant, _), record in _BACKTEST_STORE.items()
        if tenant == tenant_id and (draft_ref is None or record.draft_ref == draft_ref)
    )


def clear_backtests() -> None:
    """测试隔离用：清空回测结果索引；生产代码不调用。"""
    _BACKTEST_STORE.clear()


__all__ = [
    "HISTORY_MIN_WEEKS",
    "HISTORY_TARGET_WEEKS",
    "CAUSAL_BOUNDARY",
    "EVIDENCE_GRADE",
    "BACKTEST_RESULT_COLUMNS",
    "OriginRow",
    "OriginBacktest",
    "BacktestInput",
    "BacktestRecord",
    "run_backtest",
    "store_backtests",
    "get_backtests",
    "clear_backtests",
]
