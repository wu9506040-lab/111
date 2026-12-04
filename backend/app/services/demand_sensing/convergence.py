"""R2-T02 收敛状态：按自身样本量阶梯切换借历史 / 自身权重。

权威源：《促销与新品-技术方案.md》§2.2（ConvergenceState 字段）、§3.2 时序图、
§5 裁定 3（阶梯切换可解释优先、阈值处一次性说明）；《促销与新品-任务拆解.md》§R2-T02。

职责边界：
- 纯函数：只按自身可见观测数（own_sample_size）算阶梯档位与权重，不调用模型、
  不碰 I/O、不改动任何既有文件。
- 借历史权重随样本量单调下降、自身权重单调上升，每档两者之和恒为 1.0；
  档位阈值是「来源切换」点，跨档时携带一次性 threshold_note。
- 切换前后同水印：watermark 恒为「参考值」，不因跨档改变；本模块不产生
  P10 / P50 / P90 等正式区间措辞。
- 阶梯表可解释优先、可配置：档位阈值与权重表按品类覆盖由调用方传入 ladder。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

SOURCE_MARK_BORROWED = "借历史"
SOURCE_MARK_OWN = "仅自身"
REFERENCE_WATERMARK = "参考值"
NO_THRESHOLD_NOTE = ""

# 默认阶梯：(起始自身样本数, 借历史权重, 自身权重)。
# 从 120 起逐周追加（每周 7 条）会依次跨过 140/160/180/200/240，权重随之单调切换。
# 每一档 borrow + own 恒为 1.0；borrow 严格递减、own 严格递增。
DEFAULT_LADDER: tuple[tuple[int, float, float], ...] = (
    (0, 0.80, 0.20),
    (140, 0.65, 0.35),
    (160, 0.50, 0.50),
    (180, 0.35, 0.65),
    (200, 0.20, 0.80),
    (240, 0.10, 0.90),
)


@dataclass(frozen=True)
class LadderRung:
    """单个阶梯档位：进入该档的最小自身样本数与对应权重。"""

    min_sample_size: int
    borrow_weight: float
    own_weight: float

    def as_dict(self) -> dict[str, object]:
        return {
            "min_sample_size": self.min_sample_size,
            "borrow_weight": self.borrow_weight,
            "own_weight": self.own_weight,
        }


@dataclass(frozen=True)
class ConvergenceState:
    """一次收敛查询结果：来源标记 + 阶梯权重 + 阈值跳变说明 + 水印。

    只在 crossed 时产生 threshold_note；未跨档时为空串，避免把「当前档位」
    误读成「刚刚发生跳变」。watermark 恒定，供前端校验跳变前后同水印。
    """

    source_mark: str
    borrow_weight: float
    own_weight: float
    step: int
    own_sample_size: int
    threshold_note: str = NO_THRESHOLD_NOTE
    watermark: str = REFERENCE_WATERMARK

    def as_dict(self) -> dict[str, object]:
        return {
            "source_mark": self.source_mark,
            "borrow_weight": self.borrow_weight,
            "own_weight": self.own_weight,
            "step": self.step,
            "own_sample_size": self.own_sample_size,
            "threshold_note": self.threshold_note,
            "watermark": self.watermark,
        }


def _rungs(ladder: Sequence[tuple[int, float, float]]) -> tuple[LadderRung, ...]:
    """把外部传入的阶梯表转成不可变档位，并校验其单调性与归一性。"""
    if not ladder:
        raise ValueError("收敛阶梯表不能为空")
    rungs = tuple(
        LadderRung(min_sample_size=minimum, borrow_weight=borrow, own_weight=own)
        for minimum, borrow, own in ladder
    )
    if rungs[0].min_sample_size != 0:
        raise ValueError("收敛阶梯表必须从自身样本数 0 起步")
    previous_borrow = 2.0
    previous_own = -1.0
    previous_min = -1
    for rung in rungs:
        if rung.min_sample_size <= previous_min:
            raise ValueError("收敛阶梯的最小样本数必须严格递增")
        if not 0.0 <= rung.borrow_weight <= 1.0 or not 0.0 <= rung.own_weight <= 1.0:
            raise ValueError("收敛权重必须落在 [0, 1]")
        if abs(rung.borrow_weight + rung.own_weight - 1.0) > 1e-9:
            raise ValueError("每档借历史权重与自身权重之和必须为 1.0")
        if rung.borrow_weight >= previous_borrow or rung.own_weight <= previous_own:
            raise ValueError("借历史权重必须单调下降、自身权重必须单调上升")
        previous_min = rung.min_sample_size
        previous_borrow = rung.borrow_weight
        previous_own = rung.own_weight
    return rungs


def _step_index(sample_size: int, rungs: Sequence[LadderRung]) -> int:
    """返回 sample_size 落入的档位下标；小于 0 的输入按 0 处理。"""
    resolved = max(0, sample_size)
    step = 0
    for index, rung in enumerate(rungs):
        if resolved >= rung.min_sample_size:
            step = index
        else:
            break
    return step


def _threshold_note(
    rung: LadderRung,
    previous_borrow: float,
    previous_own: float,
) -> str:
    """跨档时的唯一一次性说明：写清跨越的样本门槛与前后权重，前后同水印。"""
    return (
        f"来源从借历史切向自身实证：自身样本达到 {rung.min_sample_size}，"
        f"借历史权重 {previous_borrow:.2f}→{rung.borrow_weight:.2f}，"
        f"自身权重 {previous_own:.2f}→{rung.own_weight:.2f}；"
        f"切换前后同为「{REFERENCE_WATERMARK}」水印（一次性说明）。"
    )


def compute_convergence(
    own_sample_size: int,
    *,
    previous_own_sample_size: int | None = None,
    ladder: Sequence[tuple[int, float, float]] = DEFAULT_LADDER,
    source_mark: str = SOURCE_MARK_BORROWED,
) -> ConvergenceState:
    """按自身样本量求收敛状态。

    previous_own_sample_size 给出上一期样本量时，只有真正跨档才产出
    threshold_note（一次性）；未给上一期时，处于带门槛的档位也给出该档位
    说明，供前端在跳变周次直接展示。两种路径的水印恒为「参考值」。
    """
    if source_mark not in (SOURCE_MARK_BORROWED, SOURCE_MARK_OWN):
        raise ValueError(f"未知来源标记：{source_mark}")
    rungs = _rungs(ladder)
    step = _step_index(own_sample_size, rungs)
    rung = rungs[step]

    note = NO_THRESHOLD_NOTE
    if previous_own_sample_size is None:
        if step > 0:
            note = _threshold_note(rung, rungs[step - 1].borrow_weight, rungs[step - 1].own_weight)
    else:
        previous_step = _step_index(previous_own_sample_size, rungs)
        if step != previous_step:
            previous_rung = rungs[previous_step]
            note = _threshold_note(rung, previous_rung.borrow_weight, previous_rung.own_weight)

    return ConvergenceState(
        source_mark=source_mark,
        borrow_weight=rung.borrow_weight,
        own_weight=rung.own_weight,
        step=step,
        own_sample_size=max(0, own_sample_size),
        threshold_note=note,
    )


def own_only_convergence(own_sample_size: int) -> ConvergenceState:
    """诚实退回（无可借相似品）时的收敛状态：借历史权重为 0，不产生跳变说明。"""
    return ConvergenceState(
        source_mark=SOURCE_MARK_OWN,
        borrow_weight=0.0,
        own_weight=1.0,
        step=0,
        own_sample_size=max(0, own_sample_size),
        threshold_note=NO_THRESHOLD_NOTE,
    )


def validate_ladder(
    ladder: Sequence[tuple[int, float, float]] = DEFAULT_LADDER,
) -> tuple[LadderRung, ...]:
    """对外暴露阶梯校验，供验收测试证伪「权重不变化 / 非单调」。"""
    return _rungs(ladder)


__all__ = [
    "DEFAULT_LADDER",
    "NO_THRESHOLD_NOTE",
    "REFERENCE_WATERMARK",
    "SOURCE_MARK_BORROWED",
    "SOURCE_MARK_OWN",
    "ConvergenceState",
    "LadderRung",
    "compute_convergence",
    "own_only_convergence",
    "validate_ladder",
]
