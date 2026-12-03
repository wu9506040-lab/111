"""SDD-T04-SPEC-F20 / VERIFY-04：误差诊断五分类（定位哪个环节错）。

权威源：施工图纸 §6.9（五类误差 + 七要素 + 证据不足不许补全因果叙事）、
§10.7.5 诊断候选；架构与编码约定 §3.6（构造测试不只测快乐路径）。

诊断只给候选原因与检验信号，不给因果结论；样本不足时整条诊断标"证据不足"。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

ERROR_CATEGORIES: tuple[str, ...] = ("数据问题", "特征问题", "模型问题", "流程问题", "结构问题")
REQUIRED_ELEMENTS: tuple[str, ...] = (
    "现象",
    "范围",
    "候选原因",
    "支持证据",
    "反证",
    "置信等级",
    "建议实验",
)
MIN_SAMPLE_N = 400


@dataclass(frozen=True)
class Diagnosis:
    """单条诊断：七要素齐全；`is_insufficient` 为真时禁止补全因果叙事。"""

    category: str
    symptom: str
    scope: str
    candidates: tuple[str, ...]
    supporting: tuple[str, ...]
    counter_evidence: tuple[str, ...]
    confidence: str
    suggested_experiment: str
    is_insufficient: bool

    def as_dict(self) -> dict[str, object]:
        """转成 API 友好纯数据（七要素字段一一对应）。"""
        return {
            "category": self.category,
            "现象": self.symptom,
            "范围": self.scope,
            "候选原因": list(self.candidates),
            "支持证据": list(self.supporting),
            "反证": list(self.counter_evidence),
            "置信等级": self.confidence,
            "建议实验": self.suggested_experiment,
            "is_insufficient": self.is_insufficient,
        }


def diagnose_errors(
    signals: Mapping[str, float | bool], *, sample_n: int, scope: str = "全体"
) -> tuple[Diagnosis, ...]:
    """按五类检验方法定位误差环节；证据不足时只给候选不给结论。"""
    insufficient = sample_n < MIN_SAMPLE_N
    rules: tuple[tuple[str, str, tuple[str, ...], str, tuple[str, ...], str], ...] = (
        (
            "数据问题",
            "系统性低估或零值率偏高",
            ("缺货率", "零值率", "更正频率"),
            "缺货日 0 被当真需求 / 退货负值回流",
            ("检查缺货标记与观测口径是否混用",),
            "构造缺货还原敏感性区间对照",
        ),
        (
            "特征问题",
            "旺季特征缺失导致分区间误差放大",
            ("特征缺失率", "特征漂移"),
            "促销 / 节假日 / 活动特征在特定季节缺失",
            ("按季节统计 exo 特征非空率",),
            "补特征后做配对回测并报 CI",
        ),
        (
            "模型问题",
            "长周期预测衰减快、残差自相关高",
            ("分区间误差", "残差自相关"),
            "模型未覆盖长周期结构或分位数漂移",
            ("按 h∈{1,2,4,8} 分层看 WAPE 与 Bias",),
            "固定协议重训并做 ±2 周平移检验",
        ),
        (
            "流程问题",
            "审批延迟或月中改数造成口径跳变",
            ("覆盖率", "审批延迟"),
            "业务可知时间放宽未经审批 / 月中人工改数",
            ("查 business_known_at 与审批引用同生共死",),
            "审计审批链并固定评估协议后重跑",
        ),
        (
            "结构问题",
            "换经销商 / 换包装后失准",
            ("断点检测", "变点分析"),
            "底层生成机制发生变点，历史权重失效",
            ("在时间轴上做变点检测并标注切换点",),
            "以变点为界分段回测、禁止跨段池化",
        ),
    )
    diagnoses: list[Diagnosis] = []
    for category, symptom, keys, candidate, support, experiment in rules:
        triggered = any(bool(signals.get(key, 0)) for key in keys)
        if not triggered and not insufficient:
            continue
        diagnoses.append(
            Diagnosis(
                category=category,
                symptom=symptom,
                scope=scope,
                candidates=(candidate,),
                supporting=support,
                counter_evidence=("未见对照组证据，不做因果归因",),
                confidence="证据不足" if insufficient else "低（候选，待实验验证）",
                suggested_experiment=experiment,
                is_insufficient=insufficient,
            )
        )
    if insufficient:
        return tuple(
            Diagnosis(
                category=category,
                symptom="样本不足，不可判定",
                scope=scope,
                candidates=("证据不足，不补全因果叙事",),
                supporting=(),
                counter_evidence=(),
                confidence="证据不足",
                suggested_experiment="延长回溯窗口或池化至 n ≥ 400 后重验",
                is_insufficient=True,
            )
            for category in ERROR_CATEGORIES
        )
    return tuple(diagnoses)


__all__ = ["ERROR_CATEGORIES", "MIN_SAMPLE_N", "REQUIRED_ELEMENTS", "Diagnosis", "diagnose_errors"]
