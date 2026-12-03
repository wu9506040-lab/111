"""S-PIPE-T06 / A25：``promote()`` 唯一生效入口的参数编排与转发。

权威源：8步流水线-设计.md §2 接口 11「只做参数编排与转发，门禁判定全部由既有
``promote()`` 完成；本流水线不提供第二条生效路径」、§3.1 生命周期状态机、
SDD规格-8步流水线.md A25。

物理边界（不可越界）：
- 本模块**不实现任何门禁**：八门禁、C1–C4、样本门槛、注入字段拒绝全部由
  ``core/guards/promote.py:promote_from_payload`` → ``promote()`` 判定；
- ``state=已发布`` 只能由 ``commit_effective_state`` 产出，入参必须是
  ``bridge_promote`` 在 promote() 全绿后签发的 ``PromoteProof``（一次性引用登记）；
  任何字典 / 手写状态 / 伪造凭证都物理拒绝，不存在第二条生效路径；
- ``state=已发布`` 必须携带非空 ``promote_ref``，跟踪起点与该发布时点绑定；
  生效在下一个预测周期体现，预测变化经引用链可追溯。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from backend.app.core.guards.promote import (
    GateResult,
    PromoteError,
    PromoteResult,
    RejectHook,
    promote_from_payload,
)
from backend.app.services.pipeline.push.confirm_service import (
    DECISION_AGREE,
    get_last_confirmation,
)
from backend.app.services.pipeline.shared.errors import PIPE_GATE_NOT_PASSED, PipelineError
from backend.app.services.pipeline.shared.refs import new_promote_ref
from backend.app.services.pipeline.shared.state_machine import (
    FACTOR_LIFECYCLE,
    LIFE_AGREED,
    LIFE_PUBLISHED,
    assert_promote_ref,
)

PROMOTE_ENTRYPOINT: Final = "api"
EFFECTIVE_FROM: Final = "下个预测周期"

# 只记录 bridge_promote 在 promote() 全绿后签发的引用；外部无法取得签发态。
_ISSUED_REF_S: set[str] = set()


@dataclass(frozen=True)
class PromoteProof:
    """``promote()`` 全绿凭证：只能由 ``bridge_promote`` 签发。"""

    experiment_id: str
    promote_ref: str
    promote_result: PromoteResult
    from_state: str
    feature_id: str
    version: str
    confirmation_ref: str
    as_of: str = ""
    _bridge_sealed: bool = False


@dataclass(frozen=True)
class EffectiveState:
    """生效状态：跟踪起点绑定 promote_ref，预测变化可追溯。"""

    state: Literal["已发布"]
    promote_ref: str
    experiment_id: str
    status: Literal["ReleaseCandidate"]
    gate_results: tuple[GateResult, ...]
    from_state: str
    confirmation_ref: str
    tracking_start_ref: str
    effective_from: str
    prediction_change_traceable: bool
    as_of: str

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "promote_ref": self.promote_ref,
            "experiment_id": self.experiment_id,
            "status": self.status,
            "gate_results": [
                {"gate": item.gate, "passed": item.passed, "detail": item.detail}
                for item in self.gate_results
            ],
            "from_state": self.from_state,
            "confirmation_ref": self.confirmation_ref,
            "tracking_start_ref": self.tracking_start_ref,
            "effective_from": self.effective_from,
            "prediction_change_traceable": self.prediction_change_traceable,
            "as_of": self.as_of,
        }


def commit_effective_state(proof: PromoteProof) -> EffectiveState:
    """唯一产 ``已发布`` 的函数：非 bridge 签发凭证 / 缺 promote_ref 物理拒绝。"""
    if not isinstance(proof, PromoteProof) or not proof._bridge_sealed:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            "生效只能经 promote() 八门禁：非 promote_bridge 签发凭证，拒绝",
        )
    if proof.promote_ref not in _ISSUED_REF_S:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "promote_ref 未经 promote() 全绿登记，生效物理拒绝"
        )
    result = proof.promote_result
    if (
        not isinstance(result, PromoteResult)
        or result.status != "ReleaseCandidate"
        or result.experiment_id != proof.experiment_id
        or not result.gate_results
        or not all(item.passed for item in result.gate_results)
    ):
        raise PipelineError(PIPE_GATE_NOT_PASSED, "八门禁未全绿或凭证与实验不匹配，拒绝生效")
    if proof.from_state != LIFE_AGREED:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"只有「已同意」可生效，来源 {proof.from_state!r} 非法",
        )
    assert_promote_ref(LIFE_PUBLISHED, proof.promote_ref)
    FACTOR_LIFECYCLE.assert_transition(proof.from_state, LIFE_PUBLISHED)
    return EffectiveState(
        state=LIFE_PUBLISHED,
        promote_ref=proof.promote_ref,
        experiment_id=proof.experiment_id,
        status=result.status,
        gate_results=result.gate_results,
        from_state=proof.from_state,
        confirmation_ref=proof.confirmation_ref,
        tracking_start_ref=proof.promote_ref,
        effective_from=EFFECTIVE_FROM,
        prediction_change_traceable=True,
        as_of=proof.as_of,
    )


def bridge_promote(
    payload: Mapping[str, object],
    *,
    tenant_id: str,
    feature_id: str,
    version: str,
    entrypoint: str = PROMOTE_ENTRYPOINT,
    on_reject: RejectHook | None = None,
) -> EffectiveState:
    """参数编排 + 转发：门禁判定全部交给既有 promote()，本函数不重复实现。"""
    if entrypoint != PROMOTE_ENTRYPOINT:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"生效入口 {entrypoint!r} 非法：只接受 api，且统一转发 promote()",
        )
    # 服务端字段注入（含自报状态 / 自报 promote_ref）物理拒绝：
    # promote_ref 只能由本模块在 promote() 全绿后签发，不接收任何入参版本。
    forbidden = {
        "status", "promote_ref", "published", "gates", "gate",
        "code", "data", "message", "tenant_id",
    }
    injected = sorted(forbidden.intersection(payload))
    if injected:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED,
            f"禁止注入服务端生效字段：{', '.join(injected)}",
        )
    confirmation = get_last_confirmation(tenant_id, feature_id, version)
    if confirmation is None or confirmation.decision != DECISION_AGREE:
        raise PipelineError(
            PIPE_GATE_NOT_PASSED, "生效前必须完成客户第 2 次点击并点「同意」"
        )
    if confirmation.state != LIFE_AGREED:
        raise PipelineError(PIPE_GATE_NOT_PASSED, "因子未处于「已同意」，不得生效")

    # 唯一门禁调用点：promote_from_payload 内部收敛到 promote() 八门禁。
    result = promote_from_payload(
        dict(payload),
        entrypoint=entrypoint,
        on_reject=on_reject,
    )
    promote_ref = new_promote_ref()
    if not promote_ref.strip():
        raise PipelineError(PIPE_GATE_NOT_PASSED, "promote_ref 不能为空")
    _ISSUED_REF_S.add(promote_ref)
    proof = PromoteProof(
        experiment_id=result.experiment_id,
        promote_ref=promote_ref,
        promote_result=result,
        from_state=confirmation.state,
        feature_id=feature_id,
        version=version,
        confirmation_ref=confirmation.confirmation_ref,
        as_of=str(payload.get("as_of", "")),
        _bridge_sealed=True,
    )
    return commit_effective_state(proof)


def clear_issued_refs() -> None:
    """仅供测试隔离；生产代码不得调用（签发引用只追加）。"""
    _ISSUED_REF_S.clear()


__all__ = [
    "PROMOTE_ENTRYPOINT",
    "EFFECTIVE_FROM",
    "PromoteProof",
    "EffectiveState",
    "commit_effective_state",
    "bridge_promote",
    "clear_issued_refs",
    "PromoteError",
]
