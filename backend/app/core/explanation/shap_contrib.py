"""SDD-T04-SPEC-E2 / VERIFY-02：第 2 层模型归因（特征贡献条，引擎诚实标注）。

权威源：施工图纸 §6.6（树模型用 TreeSHAP）、技术架构方案 §4.6；
T03 `shap_input()` 只提供特征名 + 对齐矩阵（`backend/app/plugins/models/base.py:ShapInput`）。

本环境未安装 `shap` 库，且 `shap_input()` 不含训练好的 booster，故按优先级降级：
1. 有 booster 且 shap 可用 → TreeSHAP（`is_shap=True`）；
2. 有 booster、无 shap → LightGBM `feature_importance(gain)`，明确标非 SHAP；
3. 只有矩阵 → 无监督标准化均值代理，明确标非 SHAP、不可作因果或净损益结论。
绝不把降级结果伪装成 TreeSHAP。
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

ENGINE_SHAP = "TreeSHAP"
ENGINE_LGB = "lightgbm_feature_importance"
ENGINE_PROXY = "matrix_proxy"
ENGINE_INSUFFICIENT = "insufficient_evidence"


@dataclass(frozen=True)
class Contribution:
    """单特征贡献份额（归一化到 [0,1]），direction 标明是否有符号。"""

    feature: str
    value: float
    direction: str
    method: str


@dataclass(frozen=True)
class AttributionResult:
    """模型归因结果：engine 字段即对外展示的真实引擎名。"""

    engine: str
    is_shap: bool
    base_value: float | None
    contributions: tuple[Contribution, ...]
    note: str
    sample_count: int

    def as_dict(self) -> dict[str, object]:
        """转成 API 友好纯数据；engine / note 一并透传，禁止前端改写。"""
        return {
            "engine": self.engine,
            "is_shap": self.is_shap,
            "base_value": self.base_value,
            "contributions": [
                {"feature": c.feature, "value": c.value, "direction": c.direction}
                for c in self.contributions
            ],
            "note": self.note,
            "sample_count": self.sample_count,
        }


def _normalize(values: np.ndarray) -> np.ndarray:
    total = float(np.sum(np.abs(values)))
    if total <= 1e-12:
        return np.zeros_like(values, dtype=float)
    return np.abs(values) / total


def _rank(
    names: Sequence[str], scores: np.ndarray, signed: np.ndarray | None, method: str
) -> tuple[Contribution, ...]:
    ranked = sorted(
        zip(names, scores, strict=True), key=lambda item: float(item[1]), reverse=True
    )
    contributions: list[Contribution] = []
    for index, (feature, score) in enumerate(ranked):
        if signed is not None:
            direction = "正向" if float(signed[index]) >= 0 else "负向"
        else:
            direction = "未定（无符号贡献）"
        contributions.append(
            Contribution(
                feature=str(feature),
                value=float(score),
                direction=direction,
                method=method,
            )
        )
    return tuple(contributions)


def feature_contributions(
    feature_names: Sequence[str],
    matrix: Sequence[Sequence[float]],
    *,
    model: object | None = None,
    base_value: float | None = None,
) -> AttributionResult:
    """用 T03 shap_input 输出构造贡献条；按可用性降级并诚实标注 engine。"""
    rows = np.asarray(matrix, dtype=float) if matrix else np.empty((0, 0), dtype=float)
    if rows.ndim != 2 or rows.shape[0] == 0 or rows.shape[1] != len(feature_names):
        return AttributionResult(
            engine=ENGINE_INSUFFICIENT,
            is_shap=False,
            base_value=None,
            contributions=(),
            note="样本不足或特征矩阵与特征名未对齐：不出贡献数字（证据不足）",
            sample_count=0,
        )

    # 优先级 1：TreeSHAP（仅当库与 booster 同时可用）
    if model is not None and importlib.util.find_spec("shap") is not None:
        try:
            import shap  # noqa: PLC0415 -- 按可用性延迟导入，未装时走降级分支

            explainer = shap.TreeExplainer(model)
            raw = np.asarray(explainer.shap_values(rows), dtype=float)
            if raw.ndim > 2:
                raw = np.mean(raw, axis=-1)
            if raw.ndim == 3:
                raw = np.mean(raw, axis=0)
            values = raw if raw.ndim == 2 else np.atleast_2d(raw)
            signed = np.mean(values, axis=0)
            scores = _normalize(signed)
            return AttributionResult(
                engine=ENGINE_SHAP,
                is_shap=True,
                base_value=base_value,
                contributions=_rank(feature_names, scores, signed, ENGINE_SHAP),
                note="TreeSHAP 模型归因，非因果",
                sample_count=int(rows.shape[0]),
            )
        except Exception:  # noqa: BLE001 -- 降级是本函数的承重墙，必须兜住
            pass

    # 优先级 2：LightGBM 内置 feature_importance（无 shap 库时的等价树贡献）
    importance_fn = getattr(model, "feature_importance", None) if model is not None else None
    if callable(importance_fn):
        try:
            raw_importance = np.asarray(
                importance_fn(importance_type="gain"), dtype=float
            ).reshape(-1)
            if raw_importance.shape[0] == len(feature_names):
                scores = _normalize(raw_importance)
                return AttributionResult(
                    engine=ENGINE_LGB,
                    is_shap=False,
                    base_value=base_value,
                    contributions=_rank(feature_names, scores, None, ENGINE_LGB),
                    note=(
                        "shap 库不可用；使用 LightGBM 内置 feature_importance(gain) 的"
                        "等价树贡献份额，非 TreeSHAP，模型归因非因果"
                    ),
                    sample_count=int(rows.shape[0]),
                )
        except Exception:  # noqa: BLE001 -- 降级必须兜住插件实现差异
            pass

    # 优先级 3：无监督矩阵代理（只给相对份额，不给 SHAP 值）
    column_mean = np.mean(rows, axis=0)
    column_std = np.std(rows, axis=0)
    proxy = np.abs(column_mean) / (column_std + 1e-9)
    scores = _normalize(proxy)
    return AttributionResult(
        engine=ENGINE_PROXY,
        is_shap=False,
        base_value=None,
        contributions=_rank(feature_names, scores, None, ENGINE_PROXY),
        note=(
            "无 shap 库且无模型对象；基于 shap_input 特征矩阵的标准化均值代理，"
            "非 TreeSHAP、非因果，不进入净损益或 ROI 结论"
        ),
        sample_count=int(rows.shape[0]),
    )


__all__ = [
    "ENGINE_INSUFFICIENT",
    "ENGINE_LGB",
    "ENGINE_PROXY",
    "ENGINE_SHAP",
    "AttributionResult",
    "Contribution",
    "feature_contributions",
]
