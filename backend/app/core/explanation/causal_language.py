"""SDD-T04-VERIFY-03：因果表述拦截（W5 常驻文本闸）。

权威源：施工图纸 §6.6 决策 56（因果表述违规数 = 0）、§10.5 R4
（归因卡固定标"观察性(非实验)"）；架构与编码约定 §3.5（因果边界标）。

只拦截把模型共变偷换成因果结论的动词句式；"非因果""观察性"等免责声明不命中。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

CAUSAL_DISCLAIMER = "观察性（非实验），模型归因，非因果"
OBSERVATIONAL_DISCLAIMER = "观察性（非实验）"
INSUFFICIENT_TEXT = "证据不足 / 情景假设"

# 诱导性因果动词；"非因果 / 非实验"等否定表达不在模式中，不会误伤免责声明。
_CAUSAL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<!非)(导致|造成|引起|促成|带来)"),
    re.compile(r"由于[^。；;]{0,20}(因此|所以)"),
    re.compile(r"(销量|需求|误差)(必然|一定会)(上升|下降|提升|增加)"),
)


class CausalLanguageError(ValueError):
    """因果表述违规异常；违规数必须为 0（§6.6 决策 56）。"""

    def __init__(self, phrases: tuple[str, ...]) -> None:
        super().__init__(f"检出因果表述违规 {len(phrases)} 条：{phrases}")
        self.phrases = phrases


def find_causal_phrases(text: str) -> tuple[str, ...]:
    """返回文本中命中的因果短语；不去重、不改写原文，便于审计。"""
    found: list[str] = []
    for pattern in _CAUSAL_PATTERNS:
        found.extend(match.group(0) for match in pattern.finditer(text))
    return tuple(found)


def assert_no_causal_language(texts: Iterable[str]) -> None:
    """任一文本出现因果表述即拒绝；用于归因卡与模板输出发版前自检。"""
    violations: list[str] = []
    for text in texts:
        violations.extend(find_causal_phrases(text))
    if violations:
        raise CausalLanguageError(tuple(violations))


__all__ = [
    "CAUSAL_DISCLAIMER",
    "INSUFFICIENT_TEXT",
    "OBSERVATIONAL_DISCLAIMER",
    "CausalLanguageError",
    "assert_no_causal_language",
    "find_causal_phrases",
]
