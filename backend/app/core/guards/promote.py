"""SDD-T04-SPEC-W4 / SDD-T04-VERIFY-10：promote() 唯一发布入口，八门禁 fail-closed。

权威源：施工图纸 §13.1（状态机 + 八门禁 + C1–C4 + 决策 97/108）、
技术架构方案 §4.5（W4）、§11.1.2（错误码唯一表）；架构与编码约定 §3.5。

- UI / API / Agent / 脚本 / 直连库 / 后台任务全部收敛到 `promote()`；
  `promote_from_payload()` 是唯一的原始请求入口，严格白名单解析 + 注入字段拒绝。
- 任一关失败立即拒绝，不填默认值；失败实验 append-only 入档。
- 本模块不写 SQL、不依赖 FastAPI：拒绝事件通过可选回调交给 observability 计数。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, NoReturn

# §11.1.2 权威错误码（逐字引用；GATE_FAILED:<gate> 为唯一表模板的实例）
FORBIDDEN = "FORBIDDEN"
CONFLICT = "CONFLICT"
LEAK_GUARD_VIOLATION = "LEAK_GUARD_VIOLATION"
ACTUAL_BASIS_INCOMPLETE = "ACTUAL_BASIS_INCOMPLETE"
INSUFFICIENT_SAMPLE_GATE = "GATE_FAILED:INSUFFICIENT_SAMPLE"
MIN_SAMPLE_N = 400
EFFECT_SIZE_MIN_PP = 1.0

ENTRYPOINTS: frozenset[str] = frozenset(
    {"ui", "api", "agent", "script", "direct_db", "background_task"}
)
LEAK_PATHS: tuple[str, ...] = ("sales", "feature", "event", "actual")

# 只能由服务端生成 / 注入即拒绝的字段（决策 108 的 Agent / 脚本绕过路径）
FORBIDDEN_INJECTION_FIELDS: frozenset[str] = frozenset(
    {
        "gate",
        "gates",
        "published",
        "frozen",
        "code",
        "data",
        "message",
        "tenant_id",
    }
)

RejectHook = Callable[[str, str, str], None]  # (code, entrypoint, experiment_id)


class PromoteError(ValueError):
    """携带权威错误码与失败门禁列表的发布拒绝异常。"""

    def __init__(self, code: str, message: str, failed_gates: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.failed_gates = failed_gates

    def __repr__(self) -> str:
        """便于测试与日志定位的可读表示。"""
        return (
            f"PromoteError(code={self.code!r}, failed_gates={self.failed_gates!r}, "
            f"message={self.message!r})"
        )


@dataclass(frozen=True)
class GateResult:
    """单道门禁结果；gate 名与 §13.1 八门禁表逐项对应。"""

    gate: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class PromoteResult:
    """promote() 成功输出：状态 + 八门禁结果 + 效应量与 CI。"""

    experiment_id: str
    status: Literal["ReleaseCandidate"]
    gate_results: tuple[GateResult, ...]
    effect_size_pp: float | None
    ci: tuple[float, float] | None
    alpha_family: float


@dataclass(frozen=True)
class ExperimentCandidate:
    """待发布候选：所有字段由服务端聚合，不接受客户端自报通过状态。"""

    experiment_id: str
    protocol_frozen: bool
    primary_metric: str | None
    n_comparisons: int
    sample_n: int
    verdict: str
    actual_basis_complete: bool
    leak_assertions: Mapping[str, bool]
    effect_size_pp: float | None
    ci_lower: float | None
    ci_upper: float | None
    bias_not_worse: bool
    segments_no_regression: bool
    window_stability: bool
    cost_acceptable: bool
    model_card_complete: bool
    rollback_plan_complete: bool
    approval_ref: str | None
    status: str = "Evaluated"


_FAILED_ARCHIVE: list[dict[str, object]] = []


def failed_archive() -> tuple[dict[str, object], ...]:
    """只读快照：失败实验 append-only 入档，提供者可审计、不可改写。"""
    return tuple(dict(item) for item in _FAILED_ARCHIVE)


def _archive_failure(
    candidate: ExperimentCandidate, entrypoint: str, error: PromoteError
) -> None:
    """失败入档（append-only，不删除）；只记引用与失败门禁，不记业务数值。"""
    _FAILED_ARCHIVE.append(
        {
            "experiment_id": candidate.experiment_id,
            "entrypoint": entrypoint,
            "code": error.code,
            "failed_gates": list(error.failed_gates),
        }
    )


def _gate_results(candidate: ExperimentCandidate) -> tuple[GateResult, ...]:
    """§13.1 八道门禁按固定顺序逐项判定，任一项失败不短路其余检查。"""
    leak_ok = all(candidate.leak_assertions.get(path, False) for path in LEAK_PATHS)
    effect_ok = (
        candidate.effect_size_pp is not None
        and candidate.effect_size_pp >= EFFECT_SIZE_MIN_PP
        and candidate.ci_lower is not None
        and candidate.ci_lower > 0
    )
    return (
        GateResult(
            "G1_LEAK",
            leak_ok,
            "四道防泄漏闸全过；销量/因子/事件/实际值四路径断言齐全",
        ),
        GateResult("G2_EFFECT", effect_ok, "效应量 ≥ 1 pp 且 CI 下界 > 0"),
        GateResult("G3_BIAS", candidate.bias_not_worse, "相对基线 Bias 不恶化"),
        GateResult(
            "G4_SEGMENT", candidate.segments_no_regression, "6 维分层无显著退化"
        ),
        GateResult(
            "G5_STABILITY", candidate.window_stability, "±2 周平移方向不变、下界仍 > 0"
        ),
        GateResult("G6_COST", candidate.cost_acceptable, "推理耗时与算力成本可接受"),
        GateResult(
            "G7_DOCS",
            candidate.model_card_complete and candidate.rollback_plan_complete,
            "模型卡与回滚方案齐全",
        ),
        GateResult(
            "G8_APPROVAL", bool(candidate.approval_ref), "授权审批引用存在"
        ),
    )


def promote(
    candidate: ExperimentCandidate,
    *,
    entrypoint: str,
    on_reject: RejectHook | None = None,
) -> PromoteResult:
    """唯一发布入口。fail-closed：任一校验失败都拒绝并记拒绝事件。

    校验顺序：入口白名单 → 状态机（C1/C4）→ 样本门槛 → 三口径 → 八门禁。
    """
    if entrypoint not in ENTRYPOINTS:
        raise PromoteError(
            FORBIDDEN, f"未知调用入口 {entrypoint!r}，不得绕过 promote()", (entrypoint,)
        )
    if candidate.status != "Evaluated":
        error = PromoteError(
            CONFLICT,
            f"状态 {candidate.status!r} 不可发布：只有 Evaluated 可进入发布候选",
            ("STATE",),
        )
        _archive_failure(candidate, entrypoint, error)
        if on_reject is not None:
            on_reject(error.code, entrypoint, candidate.experiment_id)
        raise error

    def reject(code: str, message: str, gates: tuple[str, ...]) -> None:
        error = PromoteError(code, message, gates)
        _archive_failure(candidate, entrypoint, error)
        if on_reject is not None:
            on_reject(error.code, entrypoint, candidate.experiment_id)
        raise error

    # C1 预注册：协议已冻结 + 主指标已声明（施工图纸 §13.1）
    if not candidate.protocol_frozen or not candidate.primary_metric:
        reject(
            FORBIDDEN,
            "C1 预注册失败：protocol_ref 未 frozen 或主指标未预注册",
            ("C1_PREREGISTRATION",),
        )
    # C2 多重比较：n_comparisons 必须记录
    if candidate.n_comparisons <= 0:
        reject(
            "GATE_FAILED:C2_MULTIPLE_COMPARISON",
            "C2 失败：n_comparisons 必须记录，α_family = 0.05/n 才可校正",
            ("C2_MULTIPLE_COMPARISON",),
        )
    # C3/C4 采样门槛：n < 400 强制证据不足（§6.7.2）
    if candidate.sample_n < MIN_SAMPLE_N:
        reject(
            INSUFFICIENT_SAMPLE_GATE,
            f"样本 {candidate.sample_n} < {MIN_SAMPLE_N}，不得判达标",
            ("INSUFFICIENT_SAMPLE",),
        )
    if candidate.verdict != "通过":
        reject(
            "GATE_FAILED:C3_EFFECT",
            f"结论 {candidate.verdict!r} 不是通过，禁止发布",
            ("C3_EFFECT",),
        )
    # C4 三口径齐全（§7.4 / §13.1）
    if not candidate.actual_basis_complete:
        reject(
            ACTUAL_BASIS_INCOMPLETE,
            "C4 失败：实际值三口径未齐全，不允许进入发布候选",
            ("C4_ACTUAL_BASIS",),
        )

    results = _gate_results(candidate)
    failed = tuple(result.gate for result in results if not result.passed)
    if failed:
        reject(
            f"GATE_FAILED:{failed[0]}",
            f"八门禁未全绿：{', '.join(failed)}",
            failed,
        )

    alpha_family = 0.05 / candidate.n_comparisons
    return PromoteResult(
        experiment_id=candidate.experiment_id,
        status="ReleaseCandidate",
        gate_results=results,
        effect_size_pp=candidate.effect_size_pp,
        ci=(
            (candidate.ci_lower, candidate.ci_upper)
            if candidate.ci_lower is not None and candidate.ci_upper is not None
            else None
        ),
        alpha_family=alpha_family,
    )


def _as_str(payload: Mapping[str, object], name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str) or not value:
        raise PromoteError(
            LEAK_GUARD_VIOLATION, f"字段 {name} 必填且为非空字符串", (name,)
        )
    return value


def _as_bool(payload: Mapping[str, object], name: str) -> bool:
    value = payload.get(name)
    if not isinstance(value, bool):
        raise PromoteError(
            LEAK_GUARD_VIOLATION, f"字段 {name} 必填且为布尔值", (name,)
        )
    return value


def _as_int(payload: Mapping[str, object], name: str) -> int:
    value = payload.get(name)
    if not isinstance(value, int) or isinstance(value, bool):
        raise PromoteError(
            LEAK_GUARD_VIOLATION, f"字段 {name} 必填且为整数", (name,)
        )
    return value


def _as_str_or_none(payload: Mapping[str, object], name: str) -> str | None:
    value = payload.get(name)
    return value if isinstance(value, str) else None


def _as_float_or_none(payload: Mapping[str, object], name: str) -> float | None:
    value = payload.get(name)
    if value is None:
        return None
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise PromoteError(
            LEAK_GUARD_VIOLATION, f"字段 {name} 必须为数值或 null", (name,)
        )
    return float(value)


def promote_from_payload(
    payload: Mapping[str, object],
    *,
    entrypoint: str,
    on_reject: RejectHook | None = None,
) -> PromoteResult:
    """五条发布路径共用的唯一原始入口：注入字段 / 伪造状态 / 缺字段一律拒绝。

    注意 `experiment_id` / `model_version` / `snapshot_id` / `as_of` /
    `evidence_grade` 是强制 fail-closed 字段，缺任一视为知识边界违规。
    """
    experiment_id = str(payload.get("experiment_id", ""))

    def reject_parsing(code: str, message: str, gates: tuple[str, ...]) -> NoReturn:
        """解析阶段拒绝也 append-only 入档 + 单独计数，不留绕过盲区。"""
        error = PromoteError(code, message, gates)
        _FAILED_ARCHIVE.append(
            {
                "experiment_id": experiment_id,
                "entrypoint": entrypoint,
                "code": code,
                "failed_gates": list(gates),
            }
        )
        if on_reject is not None:
            on_reject(code, entrypoint, experiment_id)
        raise error

    injected = sorted(FORBIDDEN_INJECTION_FIELDS.intersection(payload))
    if injected:
        reject_parsing(
            FORBIDDEN,
            f"禁止客户端注入服务端字段：{', '.join(injected)}（决策 108）",
            tuple(injected),
        )
    for required in ("experiment_id", "model_version", "snapshot_id", "as_of", "evidence_grade"):
        value = payload.get(required)
        if not isinstance(value, str) or not value:
            reject_parsing(
                LEAK_GUARD_VIOLATION, f"字段 {required} 必填且为非空字符串", (required,)
            )

    raw_leak = payload.get("leak_assertions")
    if not isinstance(raw_leak, Mapping):
        reject_parsing(
            LEAK_GUARD_VIOLATION, "leak_assertions 必填且为四路径映射", ("leak_assertions",)
        )
    leak_assertions: dict[str, bool] = {}
    for path in LEAK_PATHS:
        value = raw_leak.get(path)
        if not isinstance(value, bool):
            reject_parsing(
                LEAK_GUARD_VIOLATION, f"leak_assertions.{path} 缺失或非布尔", (path,)
            )
        leak_assertions[path] = value

    try:
        candidate = ExperimentCandidate(
            experiment_id=_as_str(payload, "experiment_id"),
            protocol_frozen=_as_bool(payload, "protocol_frozen"),
            primary_metric=_as_str_or_none(payload, "primary_metric"),
            n_comparisons=_as_int(payload, "n_comparisons"),
            sample_n=_as_int(payload, "sample_n"),
            verdict=_as_str(payload, "verdict"),
            actual_basis_complete=_as_bool(payload, "actual_basis_complete"),
            leak_assertions=leak_assertions,
            effect_size_pp=_as_float_or_none(payload, "effect_size_pp"),
            ci_lower=_as_float_or_none(payload, "ci_lower"),
            ci_upper=_as_float_or_none(payload, "ci_upper"),
            bias_not_worse=_as_bool(payload, "bias_not_worse"),
            segments_no_regression=_as_bool(payload, "segments_no_regression"),
            window_stability=_as_bool(payload, "window_stability"),
            cost_acceptable=_as_bool(payload, "cost_acceptable"),
            model_card_complete=_as_bool(payload, "model_card_complete"),
            rollback_plan_complete=_as_bool(payload, "rollback_plan_complete"),
            approval_ref=_as_str_or_none(payload, "approval_ref"),
            status=_as_str_or_none(payload, "status") or "Evaluated",
        )
    except PromoteError as exc:
        reject_parsing(exc.code, exc.message, exc.failed_gates)
    return promote(candidate, entrypoint=entrypoint, on_reject=on_reject)


def clear_failed_archive() -> None:
    """仅供测试隔离；生产代码不得调用（失败实验永久入档）。"""
    _FAILED_ARCHIVE.clear()


__all__ = [
    "ACTUAL_BASIS_INCOMPLETE",
    "CONFLICT",
    "ENTRYPOINTS",
    "FORBIDDEN",
    "FORBIDDEN_INJECTION_FIELDS",
    "INSUFFICIENT_SAMPLE_GATE",
    "LEAK_GUARD_VIOLATION",
    "LEAK_PATHS",
    "MIN_SAMPLE_N",
    "ExperimentCandidate",
    "GateResult",
    "PromoteError",
    "PromoteResult",
    "clear_failed_archive",
    "failed_archive",
    "promote",
    "promote_from_payload",
]
