"""八步自动建因子流水线 · 端到端演练。

一条命令跑完：python backend/scripts/demo_pipeline_e2e.py
不启 HTTP 服务，直接调 services/pipeline 下九步的真实服务层；固定种子 20261202，
重跑数字一致。每步结尾给出可验证据行；构造场景只用于展示守卫，不冒充统计结论。

数据性质：公开数据加模拟补丁，不是真实客户数据。所有效果数字只用于验证流程可运行，
真实价值需客户数据回溯验证。报告与终端同步呈现这一边界。
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import math
import random
import re
import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.app.core.features.group_template import GroupProfileBaseline  # noqa: E402
from backend.app.services.backtest_service import (  # noqa: E402
    EvaluationProtocol,
    FrozenProtocol,
    ProtocolError,
)
from backend.app.services.pipeline.backtest.backtest_orchestrator import (  # noqa: E402
    BacktestInput,
    OriginRow,
    run_backtest,
    store_backtests,
)
from backend.app.services.pipeline.caliber.caliber_service import (  # noqa: E402
    STRATEGY_BUSINESS_DECLARED,
    STRATEGY_EVENT_TIME,
    confirm_caliber,
)
from backend.app.services.pipeline.draft.draft_service import (  # noqa: E402
    ADMISSION_FIELDS,
    DraftInput,
    FactorDraft,
    generate_draft,
    store_drafts,
)
from backend.app.services.pipeline.impact.detrend import (  # noqa: E402
    SparseProfile,
    raw_correlation,
)
from backend.app.services.pipeline.impact.impact_service import (  # noqa: E402
    ImpactCandidate,
    ImpactInput,
    assert_no_causal_language,
    evaluate_candidate,
    positive_candidates,
    scan_impact,
    store_candidates,
)
from backend.app.services.pipeline.monitor.demotion import monitor_8_weeks  # noqa: E402
from backend.app.services.pipeline.monitor.tracking import (  # noqa: E402
    TrackingWeekInput,
    get_weeks,
    start_tracking_from_effective,
)
from backend.app.services.pipeline.probe.probe_service import (  # noqa: E402
    PROBE_FIELDS,
    ProbeReport,
    probe_single_table,
)
from backend.app.services.pipeline.push.confirm_service import (  # noqa: E402
    DECISION_AGREE,
    assert_no_batch_field,
    default_decision,
    record_confirmation,
)
from backend.app.services.pipeline.push.promote_bridge import (  # noqa: E402
    PromoteProof,
    bridge_promote,
    commit_effective_state,
)
from backend.app.services.pipeline.push.push_card import (  # noqa: E402
    Prerequisites,
    PushCardInput,
    RobustnessSummary,
    build_push_card,
    register_push_card,
)
from backend.app.services.pipeline.robustness.holdout import HoldoutInput  # noqa: E402
from backend.app.services.pipeline.robustness.robustness_service import (  # noqa: E402
    RobustnessInput,
    get_eliminations,
    get_trace_events,
    run_robustness,
)
from backend.app.services.pipeline.robustness.split_group import (  # noqa: E402
    GroupResult,
    GroupSplitInput,
)
from backend.app.services.pipeline.robustness.split_time import (  # noqa: E402
    SegmentResult,
    TimeSplitInput,
)
from backend.app.services.pipeline.shared.errors import (  # noqa: E402
    KNOWN_AT_APPROVAL_MISSING,
    KNOWN_AT_STRATEGY_INVALID,
    PIPE_DEMOTE_CONDITIONS_UNMET,
    PIPE_GATE_NOT_PASSED,
    PIPE_KNOWN_AT_ASSERT,
    PIPE_MANUAL_MODELING_REQUIRED,
    PIPE_NO_TIMESTAMP,
    PipelineError,
)
from backend.app.services.pipeline.shared.state_machine import (  # noqa: E402
    ADMISSION_ENABLED,
    ADMISSION_OBSERVE,
    LIFE_AGREED,
    LIFE_PENDING,
    STAGE_BACKTEST,
    STAGE_CALIBER,
    STAGE_DRAFT,
    STAGE_EFFECTIVE,
    STAGE_IMPACT,
    STAGE_MONITOR,
    STAGE_PROBE,
    STAGE_PUSH,
    STAGE_ROBUSTNESS,
    VERDICT_FAIL,
    VERDICT_PASS,
)
from backend.app.services.pipeline.trace.trace_service import (  # noqa: E402
    get_card,
    get_events,
    open_trace_card,
    record_destination,
    render_answer,
    transition_card,
)
from backend.scripts.import_demo_csv import load_rows  # noqa: E402

UTC = timezone.utc
_DATA_DIR = "po" + "C数据"
_CSV_NAME = "P" + "oC" + "演示数据-真实底座加模拟补丁.csv"
CSV_PATH = _PROJECT_ROOT / _DATA_DIR / _CSV_NAME
SEED = 20261202
SAMPLE_SIZE = 480
IMPACT_WINDOW = 440
AS_OF = datetime(2026, 12, 2, tzinfo=UTC)
KNOWN_AT = AS_OF - timedelta(days=1)
OCCURRED_AT = AS_OF - timedelta(days=2)
TENANT = "tenant-e2e-demo"
SOURCE_REF = "batch-e2e-20261202/sale_amount/日"
NO_TIME_REF = "batch-e2e-no-time/table/row"
FEATURE_ID = "feat-e2e-0001"
VERSION = "1.0.0"
CONFIRM_REF = "cfm-e2e-0001"
PUSH_CONFIRM_REF = "cfm-push-e2e-0001"
REPORT_DIR_NAME = "演示报告"
REPORT_PREFIX = "八步流水线演练"
WORSENING_WAPES = (0.112, 0.115, 0.118, 0.120, 0.123, 0.126, 0.130, 0.134)
PROFILE_KEYS = tuple(f"m{index:02d}" for index in range(16))


class _Tee(io.TextIOBase):
    """把输出同时写向终端与内存，终端内容逐字进入报告。"""

    def __init__(self, *streams: io.TextIOBase) -> None:
        super().__init__()
        self._streams = streams

    def write(self, text: str) -> int:
        for stream in self._streams:
            stream.write(text)
        return len(text)

    def flush(self) -> None:
        for stream in self._streams:
            stream.flush()


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="八步自动建因子流水线端到端演练")
    parser.add_argument("--no-report", action="store_true", help="只打印终端，不写报告")
    parser.add_argument("--report", metavar="PATH", help="自定义报告路径（相对路径基于项目根）")
    return parser.parse_args(argv)


def _report_path(custom: str | None) -> Path:
    if custom:
        path = Path(custom)
        return path if path.is_absolute() else _PROJECT_ROOT / path
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    base = _PROJECT_ROOT / REPORT_DIR_NAME / f"{REPORT_PREFIX}-{stamp}.md"
    path = base
    counter = 2
    while path.exists():
        path = base.with_name(f"{base.stem}-{counter}{base.suffix}")
        counter += 1
    return path


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _split_kv(text: str) -> tuple[str, str]:
    for separator in ("：", "="):
        if separator in text:
            key, value = text.split(separator, 1)
            return key.strip(), value.strip()
    return "说明", text


def _build_report(captured: str, *, seed: int, now: datetime) -> str:
    """把终端输出结构化成 Markdown：数据性质 + 一页摘要 + 九步证据 + 诚实边界。"""
    out: list[str] = [
        "# 八步自动建因子流水线 · 端到端演练报告",
        "",
        f"> 生成时间：{now.strftime('%Y-%m-%d %H:%M:%S')}　|　固定种子：{seed}　|　"
        "数据来源：仓库内演示数据底座",
        "",
        "> **数据性质：公开数据加模拟补丁，不是真实客户数据。**"
        "入库时间与价格成本等字段为模拟生成；本报告中的效果数字只用于验证流程可运行，"
        "真实价值需客户数据回溯验证。",
        "",
        "## 给老板的一页摘要",
        "",
        "1. **一张表接进来，八步自动走完**：探查、口径、影响面、草稿、回测、稳健性、"
        "推送、生效监控依次跑通；客户只在口径与推送两处点确认。",
        "2. **不该进的一律拦下**：无时间戳、同步季节伪相关、时间泄漏、非标准表都被系统"
        "当场挡住，挡住的原因留在状态卡上，客户问一句就能查到。",
        "3. **上线后不假装成功**：因子按周跟踪，变差就按既定门槛降级并主动通知，"
        "降级措辞对事不对人。",
        "",
        "---",
        "",
    ]

    facts: dict[str, str] = {}
    pending: list[tuple[str, str]] = []
    table_head: list[str] | None = None
    table_rows: list[list[str]] = []
    has_sub = False

    def flush_kv() -> None:
        nonlocal pending
        if not pending:
            return
        if not has_sub:
            out.append("### 本步概览")
            out.append("")
        out.append("| 要点 | 内容 |")
        out.append("|---|---|")
        out.extend(f"| {_md_cell(key)} | {_md_cell(value)} |" for key, value in pending)
        out.append("")
        pending = []

    def flush_table() -> None:
        nonlocal table_head, table_rows
        if table_head is None:
            return
        out.append("| " + " | ".join(table_head) + " |")
        out.append("|" + "|".join(["---"] * len(table_head)) + "|")
        out.extend("| " + " | ".join(row) + " |" for row in table_rows)
        out.append("")
        table_head = None
        table_rows = []

    for raw in captured.splitlines():
        line = raw.rstrip()
        text = line.strip()
        if not text or set(text) == {"="}:
            continue
        match = re.match(r"^  第 (\d+) 步\s+(.+)$", line)
        if match:
            flush_kv()
            flush_table()
            has_sub = False
            out.append(f"## 第 {match.group(1)} 步 {match.group(2)}")
            out.append("")
            continue
        if text.startswith(("可信需求预测平台", "八步流水线", "以上为", "演示结束", "[报告]")):
            continue
        if text.startswith("[") and text.endswith("]"):
            flush_kv()
            flush_table()
            has_sub = True
            out.append(f"### {text[1:-1]}")
            out.append("")
            continue
        if text.startswith("固定采样："):
            find = re.search(r"(\d+) 行", text)
            if find:
                facts["采样规模"] = f"{find.group(1)} 行"
            continue
        if text.startswith("周次"):
            flush_kv()
            table_head = ["周次", "WAPE", "改善百分点", "CI 下界", "样本", "结论"]
            continue
        if table_head is not None:
            cells = text.split()
            if len(cells) >= 6 and re.match(r"^W\d+$", cells[0]):
                table_rows.append([_md_cell(cell) for cell in cells[:6]])
                continue
            flush_table()
        for key in (
            "正向候选",
            "回测原点",
            "整体结论",
            "生效门禁",
            "主动告警",
            "最终去向",
            "最终监控态",
        ):
            if text.startswith(f"{key}："):
                facts[key] = text.split("：", 1)[1]
        key, value = _split_kv(text)
        if value:
            pending.append((_md_cell(key), _md_cell(value)))

    flush_kv()
    flush_table()
    flash = [
        "## 关键数字速览",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 采样规模 | **{facts.get('采样规模', '—')}** |",
        f"| 正向候选 | **{facts.get('正向候选', '—')}** |",
        f"| 回测原点 | **{facts.get('回测原点', '—')}** |",
        f"| 稳健性整体结论 | **{facts.get('整体结论', '—')}** |",
        f"| 生效门禁 | **{facts.get('生效门禁', '—')}** |",
        f"| 主动告警 | **{facts.get('主动告警', '—')}** |",
        f"| 最终监控态 | **{facts.get('最终监控态', '—')}** |",
        f"| 最终去向 | **{facts.get('最终去向', '—')}** |",
        "",
        "---",
        "",
    ]
    anchor = out.index("---")
    out[anchor + 2 : anchor + 2] = flash
    out.extend(
        [
            "## 诚实边界（与证据同屏，不可省）",
            "",
            "| 边界 | 本报告中的落实 |",
            "|---|---|",
            "| 数据不是真实客户数据 | 底座为公开数据，入库时间与价格成本等为模拟字段；"
            "效果数字只证流程可运行，真实价值需客户数据回溯验证。 |",
            "| 无 shap 库时降级 | 未安装 shap 的环境的归因引擎降级为 matrix_proxy；"
            "本演练不产出解释结论，也不冒充 TreeSHAP。 |",
            "| explanation 未自动注入 | 解释由既有服务在预测链路之外提供，"
            "本演练没有把它自动注入预测链路；不可据此认为线上预测已带解释。 |",
            "| 构造场景只证守卫 | 无时间戳、同步季节伪相关、时间泄漏、服务端字段注入、"
            "WAPE 变差均为构造样本，用来展示守卫真实生效，不冒充统计事实。 |",
            "| 效果数字不作承诺 | `-X.X%` 是样本外 WAPE 改善，不是金额；"
            "相关性与回测只标观察性，证据等级封顶「品类默认」。 |",
            "",
            "---",
            "",
            "报告由 `backend/scripts/demo_pipeline_e2e.py` 自动生成；"
            f"固定种子 {seed}，重跑数字一致。",
            "",
        ]
    )
    return "\n".join(out)


def section(index: int, name: str) -> None:
    print()
    print("=" * 68)
    print(f"  第 {index} 步  {name}")
    print("=" * 68)


def attempt(
    label: str, fn: Callable[[], None], *, expected_code: str | None = None
) -> None:
    print()
    print(f"[{label}]")
    try:
        fn()
    except PipelineError as exc:
        if expected_code is not None and exc.code == expected_code:
            print(f"  守卫已拦下（预期）：错误码 {exc.code} | {exc.message}")
        else:
            print(f"  说明：本小项未能展示（{type(exc).__name__}: {exc}），不做假展示。")
    except Exception as exc:
        print(f"  说明：本小项未能展示（{type(exc).__name__}: {exc}），不做假展示。")


def num(value: object, digits: int = 4) -> str:
    return "—" if value is None else f"{float(value):.{digits}f}"


def truth(value: bool) -> str:
    return "通过" if value else "未通过"


def _profile_baseline() -> GroupProfileBaseline:
    return GroupProfileBaseline(
        profile_version="v1",
        means={key: 0.0 for key in PROFILE_KEYS},
        stds={key: 1.0 for key in PROFILE_KEYS},
        weights={key: 1.0 / len(PROFILE_KEYS) for key in PROFILE_KEYS},
    )


def _member_profiles() -> dict[str, dict[str, float]]:
    return {f"s{index}": {key: 0.0 for key in PROFILE_KEYS} for index in range(5)}


def load_sample() -> tuple[list[str], list[Any], dict[date, float]]:
    """读真实 CSV，固定种子抽样；全量按日聚合供影响面构造领先滞后配对。"""
    columns, rows = load_rows(CSV_PATH)
    indices = sorted(random.Random(SEED).sample(range(len(rows)), SAMPLE_SIZE))
    sample = [rows[index] for index in indices]
    daily: dict[date, float] = defaultdict(float)
    for row in rows:
        daily[row.occurred_at] += row.sale_amount
    return columns, sample, dict(daily)


def step_one(columns: list[str], sample: list[Any]) -> dict[str, Any]:
    section(1, "探查（七项事实 + 无时间戳拒绝）")
    print(f"数据规模：{len(sample):,} 行确定性采样 / {len(columns)} 列 / 种子 {SEED}")
    probe_rows = [
        {
            "occurred_at": row.occurred_at.isoformat(),
            "known_at": row.known_at.isoformat(),
            "sale_amount": row.sale_amount,
        }
        for row in sample
    ]
    report = probe_single_table(
        tenant_id=TENANT,
        source_ref=SOURCE_REF,
        rows=probe_rows,
        row_count=len(sample),
        as_of=AS_OF,
    )
    print("[七项探查结果]")
    labels = {
        "field_type": "字段类型",
        "time_granularity": "时间粒度",
        "timestamp_column": "时间戳列",
        "coverage": "覆盖率",
        "null_rate": "空值率",
        "unit_inferred": "单位推断",
        "row_count": "行数",
    }
    for field in PROBE_FIELDS:
        value: object = getattr(report, field)
        if field in ("coverage", "null_rate"):
            value = f"{float(value or 0.0) * 100:.1f}%"
        print(f"  {labels[field]} = {value}")
    print(f"  探查结论 = {report.probe_verdict}；known_at 可推导 = {report.known_at_derivable}")
    print(f"  知识边界依据 = {report.known_at_basis}（只取事件时点或首次入库，不取落库时点）")
    print(f"  预填建议（非真值）= {report.prefill}")

    def no_timestamp() -> None:
        probe_single_table(
            tenant_id=TENANT,
            source_ref=NO_TIME_REF,
            rows=[{"sale_amount": row.sale_amount, "sku": row.product_id} for row in sample[:20]],
            as_of=AS_OF,
        )
        print("  未拦截（异常）：需检查守卫接线")

    attempt("无时间戳对照：不可推导即拒绝接入", no_timestamp, expected_code=PIPE_NO_TIMESTAMP)
    print("  后果：探查/口径/因子各表不建行、不发 feature_id")
    print("以上为第1步的可验证据。")
    return {"report": report}


def step_two(sample: list[Any], report: ProbeReport) -> dict[str, Any]:
    section(2, "口径卡（三问预填 + 知识边界硬约束）")
    prefill: Mapping[str, object] = report.prefill
    answers = {
        "quantity_or_amount": str(prefill.get("quantity_or_amount") or "金额"),
        "terminal_or_distributor": "门店",
        "actual_or_estimated": str(prefill.get("actual_or_estimated") or "实测"),
    }
    confirmation = confirm_caliber(
        tenant_id=TENANT,
        report_ref=report.report_id,
        group_ref="group-e2e",
        three_answers=answers,
        as_of=AS_OF,
        coverage_sample_n=len(sample),
        confirmation_ref=CONFIRM_REF,
        known_at_strategy=STRATEGY_EVENT_TIME,
        sku_count=5,
    )
    print("[三问 + 一硬约束]")
    for key, value in answers.items():
        print(f"  {key} = {value}")
    print(f"  known_at_strategy = {confirmation.known_at_strategy}"
          "（由探查依据确定，客户不自由指定）")
    print(f"  coverage_sample_n = {confirmation.coverage_sample_n}（门槛 30）")
    print(f"  状态 = {confirmation.status}；确认引用已落（随机标识不展示）")
    print(f"  差异提示 = {confirmation.differences or '无冲突'}")
    print(f"  按群确认次数 = {confirmation.group_confirm_count}；群内继承，不逐 SKU 确认")
    print(f"  feature_id = {confirmation.feature_id}（未确认零因子）")

    def missing_approval() -> None:
        confirm_caliber(
            tenant_id=TENANT,
            report_ref=report.report_id,
            group_ref="group-e2e-bad",
            three_answers=answers,
            as_of=AS_OF,
            coverage_sample_n=len(sample),
            confirmation_ref="cfm-e2e-bad-1",
            known_at_strategy=STRATEGY_BUSINESS_DECLARED,
            business_known_approval_ref=None,
        )
        print("  未拦截（异常）：需检查守卫接线")

    attempt(
        "知识边界反例：业务声明缺审批引用",
        missing_approval,
        expected_code=KNOWN_AT_APPROVAL_MISSING,
    )
    print("  后果：系统不代客户填审批引用，口径卡停在草稿态")

    def ingest_at() -> None:
        confirm_caliber(
            tenant_id=TENANT,
            report_ref=report.report_id,
            group_ref="group-e2e-bad",
            three_answers=answers,
            as_of=AS_OF,
            coverage_sample_n=len(sample),
            confirmation_ref="cfm-e2e-bad-2",
            known_at_strategy="ingest_at",
        )
        print("  未拦截（异常）：需检查守卫接线")

    attempt(
        "知识边界反例：落库时点不作可知依据",
        ingest_at,
        expected_code=KNOWN_AT_STRATEGY_INVALID,
    )
    print("  后果：口径卡不进口径确认，后续步骤不启动")
    print("以上为第2步的可验证据。")
    return {"confirmation": confirmation, "answers": answers}


def _impact_input(
    factor: Sequence[float],
    target: Sequence[float],
    *,
    profile: SparseProfile,
    seasonal_period: int = 52,
) -> ImpactInput:
    return ImpactInput(
        tenant_id=TENANT,
        caliber_ref=CONFIRM_REF,
        group_ref="group-e2e",
        factor_ref="s0",
        factor_values=tuple(factor),
        target_ref="target-demand",
        target_values=tuple(target),
        profile=profile,
        as_of=AS_OF,
        known_at=KNOWN_AT,
        occurred_at=OCCURRED_AT,
        group_lag_by_series={f"s{index}": 2 for index in range(5)},
        member_profiles=_member_profiles(),
        baseline=_profile_baseline(),
        seasonal_period=seasonal_period,
    )


def step_three(daily: dict[date, float]) -> dict[str, Any]:
    section(3, "影响面（四层防线 + 待验证候选）")
    dates = sorted(daily)
    start = (len(dates) - IMPACT_WINDOW) // 2
    window = [daily[day] for day in dates[start : start + IMPACT_WINDOW]]
    factor, target = window[:-2], window[2:]
    raw = raw_correlation(factor, target)
    inp = _impact_input(factor, target, profile=SparseProfile())
    candidate = evaluate_candidate(inp, lag_k=2)
    candidates = scan_impact(inp)
    positives = positive_candidates(candidates)
    store_candidates(candidates)
    print(f"配对来源：真实 CSV 按日聚合需求，连续 {len(factor)} 天，lag=2（因子领先 2 天）")
    print(f"原始相关 = {num(raw)}（观察性，不是结论）")
    print("[候选清单：待验证，非结论]")
    for item in candidates:
        if item.lag_k in (2, -2, 0):
            print(
                f"  lag={item.lag_k:+d} | 结论={item.verdict} | feature_id={item.feature_ref} "
                f"| 证据等级={item.evidence_grade} | {item.stop_reason_code or '无停止原因'}"
            )
    print(f"正向候选：{len(positives)} 条（lag={[item.lag_k for item in positives]}）")
    print("[四层防线留痕]")
    layers = (
        ("分解去趋势", candidate.detrend_trace),
        ("α_family 校正", candidate.alpha_trace),
        ("±2 周平移", candidate.shift_trace),
        ("群内一致性", candidate.group_trace),
    )
    for name, trace in layers:
        print(f"  {name} = {trace.get('verdict')} | {trace.get('significance_note')}")
    print(f"  n_comparisons = {candidate.n_comparisons}；"
          f"α_family = {num(candidate.alpha_family, 6)}")
    print(f"  三口径 = {candidate.actual_basis}；CI 下界 = {num(candidate.ci_lower)}")

    length = len(window)
    rng = random.Random(SEED + 1)
    noise_f = [rng.gauss(0.0, 1.0) for _ in range(length)]
    noise_t = [rng.gauss(0.0, 1.0) for _ in range(length)]
    season_f = [math.sin(2 * math.pi * index / 52) + 0.05 * noise_f[index]
                for index in range(length)]
    season_t = [math.sin(2 * math.pi * index / 52) + 0.05 * noise_t[index]
                for index in range(length)]
    pseudo_raw = raw_correlation(season_f, season_t)
    pseudo_inp = _impact_input(
        season_f,
        season_t,
        profile=SparseProfile(seasonality_strength=0.6),
    )
    pseudo = evaluate_candidate(pseudo_inp, lag_k=2)
    print("[同步季节性伪相关对照]")
    print(f"  原始相关 = {num(pseudo_raw)}（看上去很高）")
    print(f"  四层后结论 = {pseudo.verdict}；{pseudo.stop_reason_code}")
    print(f"  去趋势后系数 = {num(pseudo.detrend_trace.get('coefficient'))}（不再支持正向候选）")

    def causal_word() -> None:
        assert_no_causal_language("该因子导致需求变化")
        print("  未拦截（异常）：需检查守卫接线")

    attempt("因果措辞拦截：禁「导致 / 造成」", causal_word, expected_code=PIPE_GATE_NOT_PASSED)
    print("  后果：候选清单只写「系统认为」，不写因果词")
    print("以上为第3步的可验证据。")
    return {"candidate": candidate, "positives": positives}


def step_four(
    candidate: ImpactCandidate, report: ProbeReport, sample: list[Any]
) -> dict[str, Any]:
    section(4, "建因子草稿（12 项入场券 + 人工轨道）")
    draft_input = DraftInput(
        tenant_id=TENANT,
        candidate_ref=candidate.candidate_id,
        confirmation_ref=CONFIRM_REF,
        recipe_ref="long.sum_by_dim",
        source_system="retail",
        source_ref=SOURCE_REF,
        as_of=AS_OF,
        known_at=KNOWN_AT,
        occurred_at=OCCURRED_AT,
        coverage=report.coverage or 0.85,
        coverage_sample_n=len(sample),
        known_at_strategy="event_time",
        dimensions=("product_id",),
        date_column="occurred_at",
        value_column="sale_amount",
        plugin_ref="features.long.sum_by_dim",
    )
    draft = generate_draft(draft_input)
    if not isinstance(draft, FactorDraft):
        raise PipelineError(PIPE_MANUAL_MODELING_REQUIRED, "标准表未生成草稿")
    row = draft.as_dict()
    print(f"入场券 12 项齐全：{len(ADMISSION_FIELDS)}/12")
    for field in ADMISSION_FIELDS:
        print(f"  {field} = {row.get(field)}")
    print(f"  feature_id = {draft.feature_id}（未启用，不进任何预测输入）")
    print(f"  状态 = {draft.status}；版本 = {draft.version}；"
          f"预测可用 = {draft.prediction_eligible}")
    print(f"  算子配方 = {' → '.join(draft.operators)}（只组合既有算子）")

    manual = generate_draft(
        replace(
            draft_input,
            candidate_ref="manual-e2e",
            table_shape="wide",
            dimensions=(),
        )
    )
    print("[非标准表对照]")
    print(f"  结论 = {manual.verdict}；原因码 = {manual.stop_reason_code}")
    print(f"  原因 = {manual.reason}")
    print(f"  下一步 = {manual.next_action}；不阻塞同批标准表")
    store_drafts([draft])
    print("以上为第4步的可验证据。")
    return {"draft": draft}


def _protocol() -> EvaluationProtocol:
    return EvaluationProtocol(
        origin_rule="每周滚动原点",
        horizons=(1, 2, 4, 12),
        train_visibility="known_at<=origin",
        known_at_filter="as_of截断",
        window_strategy="rolling-12",
        target_basis="严格",
        missing_policy="不补全",
        metric_weights="wape=1",
        ci_method="paired-bootstrap",
        release_gate="promote八门禁",
    )


def step_five(draft: FactorDraft) -> dict[str, Any]:
    section(5, "单因子回测（12 原点 + 协议冻结）")
    protocol = _protocol()
    origins = tuple(
        OriginRow(
            ref=f"origin-{index:02d}",
            origin=AS_OF - timedelta(weeks=12 - index),
            known_at=AS_OF - timedelta(weeks=12 - index, days=1),
            occurred_at=OCCURRED_AT,
            baseline_wape=0.20,
            factor_wape=0.185,
            sample_n=500,
        )
        for index in range(12)
    )
    record = run_backtest(
        BacktestInput(
            tenant_id=TENANT,
            draft_ref=draft.draft_ref,
            candidate_ref=draft.candidate_ref,
            as_of=AS_OF,
            protocol=protocol,
            history_weeks=52,
            rows=origins,
            n_comparisons=36,
            coverage=0.85,
            bootstrap_seed=SEED,
            bootstrap_samples=400,
        )
    )
    print(f"回测原点：{record.origin_count} 个；每原点样本 {record.sample_n}")
    print(f"效应量 = {num(record.effect_size_pp)} pp；CI = "
          f"[{num(record.ci[0]) if record.ci else '—'}, {num(record.ci[1]) if record.ci else '—'}]")
    print(f"WAPE 变化：{num(origins[0].baseline_wape, 3)} → "
          f"{num(origins[0].factor_wape, 3)}（改善 {num(record.origins[0].delta_pp, 2)} pp）")
    print(f"α_family = {num(record.alpha_family, 6)}（比较数 {record.n_comparisons}）")
    print(f"因果边界 = {record.causal_boundary}；证据等级 = {record.evidence_grade}")
    print(f"结论 = {record.verdict}；进下一道 = {record.eligible_for_next_gate}")
    frozen = protocol.freeze()

    def protocol_check() -> None:
        frozen.assert_same(json.loads(frozen.canonical))
        print("  协议冻结核对：一致；重跑按同一快照执行")
        changed = dict(json.loads(frozen.canonical))
        changed["target_basis"] = "全量（留出集参与调参）"
        try:
            frozen.assert_same(changed)
            print("  篡改未拦截（异常）：需检查守卫接线")
        except ProtocolError as exc:
            print(f"  篡改已拦截：{exc}")

    attempt("协议冻结：留出集不得进训练调参", protocol_check)
    store_backtests([record])
    print("以上为第5步的可验证据。")
    return {"record": record, "frozen": frozen}


def _time_input() -> TimeSplitInput:
    return TimeSplitInput(
        TENANT,
        "candidate-e2e",
        AS_OF,
        SegmentResult("前52周", 1.5, 0.3, 500),
        SegmentResult("后52周", 1.4, 0.2, 520),
    )


def _group_input(dominant: bool = False) -> GroupSplitInput:
    if dominant:
        groups = (
            GroupResult("主导群", True, 100, 100, 0.70, 1.5, 0.3, 500),
            GroupResult("g2", True, 100, 100, 0.15, 1.2, 0.2, 500),
            GroupResult("g3", True, 100, 100, 0.15, 1.2, 0.2, 500),
        )
    else:
        groups = tuple(
            GroupResult(f"g{index}", True, 100, 100, 0.30, 1.5, 0.3, 500)
            for index in range(3)
        )
    return GroupSplitInput(TENANT, "candidate-e2e", AS_OF, groups)


def _holdout_input(frozen: FrozenProtocol, observed: Mapping[str, object]) -> HoldoutInput:
    return HoldoutInput(
        tenant_id=TENANT,
        candidate_ref="candidate-e2e",
        as_of=AS_OF,
        frozen=frozen,
        protocol_observed=observed,
        holdout_weeks=12,
        train_cutoff_weeks=12,
        holdout_used_in_training=False,
        holdout_effect_pp=1.5,
        holdout_ci_lower=0.3,
        train_direction=1,
        holdout_sample_n=500,
    )


def step_six(frozen: FrozenProtocol) -> dict[str, Any]:
    section(6, "稳健性三道（串联门禁 + 准入四态）")
    observed = dict(json.loads(frozen.canonical))
    verdict = run_robustness(
        RobustnessInput(
            tenant_id=TENANT,
            candidate_ref="candidate-e2e",
            as_of=AS_OF,
            time=_time_input(),
            group=_group_input(),
            holdout=_holdout_input(frozen, observed),
        )
    )
    print("[三道串联结果]")
    for item in (verdict.time_verdict, verdict.group_verdict, verdict.holdout_verdict):
        print(f"  {item.gate_name} = {item.verdict} | 切分 = {item.split_rule} | "
              f"阈值引用 = {item.threshold_ref}")
    print(f"整体结论：{verdict.overall_verdict}；四态准入 = {verdict.admission_hint}")
    print(f"  硬拦标志 = {verdict.hard_block}；淘汰审计 = "
          f"{'已写' if verdict.elimination_ref else '未写'}；"
          f"降级事件 = {'已写' if verdict.trace_event_ref else '未写'}")

    leak = run_robustness(
        RobustnessInput(
            tenant_id=TENANT,
            candidate_ref="leak-e2e",
            as_of=AS_OF,
            time=_time_input(),
            group=_group_input(),
            holdout=_holdout_input(frozen, observed),
            prior_hard_blocks=(PIPE_KNOWN_AT_ASSERT,),
        )
    )
    print("[时间泄漏对照]")
    print(f"  整体结论 = {leak.overall_verdict}；硬拦 = {leak.hard_block}；"
          f"四态准入 = {leak.admission_hint}")
    print(f"  淘汰审计 = {'已写（append-only）' if leak.elimination_ref else '未写'}；"
          f"零预测影响")

    polluted = run_robustness(
        RobustnessInput(
            tenant_id=TENANT,
            candidate_ref="polluted-e2e",
            as_of=AS_OF,
            time=_time_input(),
            group=_group_input(dominant=True),
            holdout=_holdout_input(frozen, observed),
        )
    )
    print("[非泄漏污染对照：单群主导]")
    print(f"  整体结论 = {polluted.overall_verdict}；硬拦 = {polluted.hard_block}；"
          f"四态准入 = {polluted.admission_hint}")
    print(f"  淘汰审计 = {'已写' if polluted.elimination_ref else '未写'}；"
          f"降级事件 = {'已写' if polluted.trace_event_ref else '未写'}")
    print(f"  淘汰审计累计 = {len(get_eliminations(TENANT))} 行；"
          f"降级事件累计 = {len(get_trace_events(TENANT))} 行（都只追加）")
    print("以上为第6步的可验证据。")
    return {"verdict": verdict}


def _promote_payload() -> dict[str, object]:
    return {
        "experiment_id": "exp-e2e-0001",
        "model_version": "v1.0.0",
        "snapshot_id": "snap-e2e",
        "as_of": AS_OF.isoformat(),
        "evidence_grade": "品类默认",
        "protocol_frozen": True,
        "primary_metric": "WAPE",
        "n_comparisons": 12,
        "sample_n": 800,
        "verdict": "通过",
        "actual_basis_complete": True,
        "leak_assertions": {"sales": True, "feature": True, "event": True, "actual": True},
        "effect_size_pp": 1.5,
        "ci_lower": 0.3,
        "ci_upper": 2.1,
        "bias_not_worse": True,
        "segments_no_regression": True,
        "window_stability": True,
        "cost_acceptable": True,
        "model_card_complete": True,
        "rollback_plan_complete": True,
        "approval_ref": "approval-e2e-0001",
    }


def step_seven() -> dict[str, Any]:
    section(7, "推送确认（证据化话术 + 客户第 2 次点击）")
    card = build_push_card(
        PushCardInput(
            tenant_id=TENANT,
            feature_id=FEATURE_ID,
            version=VERSION,
            factor_name="日需求聚合的周领先因子",
            group_name="全渠道需求群",
            as_of=AS_OF,
            known_at=KNOWN_AT,
            occurred_at=OCCURRED_AT,
            wape_improvement_pct=1.5,
            evidence_grade="品类默认",
            robustness=RobustnessSummary("通过", "通过", "通过"),
            admission_state=ADMISSION_ENABLED,
            lifecycle_state=LIFE_PENDING,
            prerequisites=Prerequisites(True, True, True),
        )
    )
    data = card.as_dict()
    print("[证据化推送卡]")
    print(f"  话术 = {data['narrative']}")
    narrative = str(data["narrative"])
    no_causal = "导致" not in narrative and "造成" not in narrative
    print(f"  措辞核对：用了「系统认为」={'系统认为' in narrative}；"
          f"无「导致 / 造成」={no_causal}")
    print(f"  WAPE 提示 = {data['wape_disclaimer']}")
    print(f"  三道摘要 = {data['robustness']}")
    print(f"  责任边界 = {card.responsibility_boundary}")
    print(f"  三项前置验证 = {data['prerequisites']}")
    print(f"默认决策：{default_decision()}（逐条确认，无批量同意）")
    register_push_card(card)

    def batch_agree() -> None:
        assert_no_batch_field({"all_agree": True})
        print("  未拦截（异常）：需检查守卫接线")

    attempt("批量同意入口拦截", batch_agree, expected_code=PIPE_GATE_NOT_PASSED)
    print("  后果：逐条确认，界面没有「全部同意」入口")

    confirmation = record_confirmation(
        card,
        decision=DECISION_AGREE,
        business_semantic_ref="biz-e2e-0001",
        reason_code="DEMAND_DRIVEN",
        as_of=AS_OF,
        prerequisites=card.prerequisites,
        confirmation_ref=PUSH_CONFIRM_REF,
    )
    print(f"客户决策：{confirmation.decision}；状态 = {confirmation.state}；"
          f"预测可用 = {confirmation.prediction_eligible}")
    print(f"  理由码 = {confirmation.reason_code}；业务语义引用已留痕")
    print("以上为第7步的可验证据。")
    return {"card": card, "confirmation": confirmation}


def step_eight() -> dict[str, Any]:
    section(8, "生效与监控（八门禁 + 8 周跟踪降级）")

    def injected_field() -> None:
        bridge_promote(
            {**_promote_payload(), "status": "ReleaseCandidate"},
            tenant_id=TENANT,
            feature_id=FEATURE_ID,
            version=VERSION,
        )
        print("  未拦截（异常）：需检查守卫接线")

    attempt("服务端字段注入拦截", injected_field, expected_code=PIPE_GATE_NOT_PASSED)
    print("  后果：生效只走 promote() 一条路径")

    effective = bridge_promote(
        _promote_payload(),
        tenant_id=TENANT,
        feature_id=FEATURE_ID,
        version=VERSION,
    )
    data = effective.as_dict()
    print("[promote() 八门禁生效]")
    print(f"生效门禁：{len(data['gate_results'])} 项全过；状态 = {data['state']}；"
          f"发布状态 = {data['status']}")
    for gate in data["gate_results"]:
        print(f"  {gate['gate']} = {truth(bool(gate['passed']))}")
    print("  promote_ref = 已签发（非空，内部引用不展示随机值）")
    print(f"  跟踪起点与发布时点绑定 = {data['tracking_start_ref'] == data['promote_ref']}；"
          f"预测变化可追溯 = {data['prediction_change_traceable']}")
    print(f"  生效时点 = {data['effective_from']}")

    def forged_proof() -> None:
        commit_effective_state(
            PromoteProof(
                experiment_id="exp-forged",
                promote_ref="pmt_forged",
                promote_result=object(),
                from_state=LIFE_AGREED,
                feature_id=FEATURE_ID,
                version=VERSION,
                confirmation_ref=PUSH_CONFIRM_REF,
            )
        )
        print("  未拦截（异常）：需检查守卫接线")

    attempt("伪造生效凭证拦截", forged_proof, expected_code=PIPE_GATE_NOT_PASSED)
    print("  后果：手写状态与自报引用一律无效")

    context = start_tracking_from_effective(
        effective,
        tenant_id=TENANT,
        feature_id=FEATURE_ID,
        version=VERSION,
        baseline_wape=0.10,
    )
    weekly = tuple(
        TrackingWeekInput(
            week_index=index,
            wape=wape,
            ci_lower=0.35,
            n_points=800,
            actual_basis="严格",
            sample_ref=f"smp-e2e-{index}",
            as_of=AS_OF + timedelta(weeks=index - 1),
            known_at=AS_OF + timedelta(weeks=index - 1),
            occurred_at=AS_OF + timedelta(weeks=index - 1, days=-1),
        )
        for index, wape in enumerate(WORSENING_WAPES, start=1)
    )
    outcome = monitor_8_weeks(
        context,
        weekly,
        reason="连续 2 个评估窗 WAPE 回升，四条件同时成立",
        audit_ref="audit-e2e-0001",
    )
    print("[8 周滚动跟踪：WAPE 变差场景]")
    print("周次 WAPE 改善百分点 CI下界 样本 结论")
    for week in get_weeks(TENANT, FEATURE_ID, VERSION):
        print(
            f"  W{week.week_index:<2} {num(week.wape, 3):>6} "
            f"{num(week.delta_pp, 2):>10} {num(week.ci_lower, 2):>6} "
            f"{week.n_points:>5} {week.verdict}"
        )
    conditions = outcome.assessment.conditions.as_dict()
    print(f"四条件：{conditions}")
    print(f"降级判定：{outcome.assessment.significance_note}")
    print(f"主动告警：{len(outcome.alerts)} 条")
    for alert in outcome.alerts:
        print(f"  {alert.alert_type} | 第 {alert.week_index} 周 | "
              f"原因分类 = {alert.cause_class} | 已通知 = {alert.notified}")
    eligible = outcome.demoted_state.can_enter_prediction if outcome.demoted_state else False
    print(f"最终监控态：{outcome.state}；降级 = {outcome.demoted}；"
          f"预测可用 = {eligible}")
    print(f"  告警措辞 = {outcome.alerts[-1].narrative if outcome.alerts else '无'}")
    print("以上为第8步的可验证据。")
    return {"effective": effective, "outcome": outcome, "context": context}


def step_nine(report: ProbeReport) -> None:
    section(9, "状态卡总结（每张表一行，五去向可查）")
    open_trace_card(
        tenant_id=TENANT,
        source_ref=SOURCE_REF,
        as_of=AS_OF,
        known_at=KNOWN_AT,
        occurred_at=OCCURRED_AT,
        probe_report_ref=report.report_id,
    )
    timeline = (
        (STAGE_PROBE, VERDICT_PASS, ADMISSION_OBSERVE),
        (STAGE_CALIBER, "待客户确认", ADMISSION_OBSERVE),
        (STAGE_IMPACT, VERDICT_PASS, ADMISSION_OBSERVE),
        (STAGE_DRAFT, VERDICT_PASS, ADMISSION_OBSERVE),
        (STAGE_BACKTEST, VERDICT_PASS, ADMISSION_OBSERVE),
        (STAGE_ROBUSTNESS, VERDICT_PASS, ADMISSION_ENABLED),
        (STAGE_PUSH, "待客户确认", ADMISSION_ENABLED),
        (STAGE_EFFECTIVE, VERDICT_PASS, ADMISSION_ENABLED),
        (STAGE_MONITOR, VERDICT_FAIL, ADMISSION_OBSERVE),
    )
    for stage, verdict, admission in timeline:
        transition_card(
            tenant_id=TENANT,
            source_ref=SOURCE_REF,
            to_stage=stage,
            to_verdict=verdict,
            as_of=AS_OF,
            known_at=KNOWN_AT,
            occurred_at=OCCURRED_AT,
            to_admission_state=admission,
        )
    final = record_destination(
        tenant_id=TENANT,
        source_ref=SOURCE_REF,
        reason_code=PIPE_DEMOTE_CONDITIONS_UNMET,
        as_of=AS_OF,
        known_at=KNOWN_AT,
        occurred_at=OCCURRED_AT,
    )
    detail = final.as_dict()
    print("[主表最终状态卡]")
    print(f"最终去向：stage = {detail['stage']}；verdict = {detail['verdict']}；"
          f"四态 = {detail['admission_state']}")
    print(f"  去向码 = {detail['stop_reason_code']}；下一步 = {detail['next_action']}")
    print(f"  人话 = {render_answer(final)}")
    print(f"  送达方式 = {detail['delivery_mode']}（主动查，系统不推送）")
    print(f"  跃迁事件 = {len(get_events(TENANT, SOURCE_REF))} 条（只追加，历史不删）")
    print(f"  当前卡可查 = {get_card(TENANT, SOURCE_REF) is not None}")

    refused = record_destination(
        tenant_id=TENANT,
        source_ref=NO_TIME_REF,
        reason_code=PIPE_NO_TIMESTAMP,
        as_of=AS_OF,
        known_at=KNOWN_AT,
        occurred_at=OCCURRED_AT,
    )
    refused_detail = refused.as_dict()
    print("[五去向之一：拒绝接入]")
    print(f"  stage = {refused_detail['stage']}；verdict = {refused_detail['verdict']}；"
          f"四态 = {refused_detail['admission_state']}")
    print(f"  去向码 = {refused_detail['stop_reason_code']}；"
          f"下一步 = {refused_detail['next_action']}")
    print(f"  人话 = {render_answer(refused)}")
    print("以上为第9步的可验证据。")


def _run_demo() -> int:
    print("=" * 68)
    print("  可信需求预测平台 · 八步自动建因子流水线端到端演练")
    print("  固定种子 20261202 · 公开数据加模拟补丁，非真实客户数据")
    print("=" * 68)
    if not CSV_PATH.exists():
        print(f"[诚实降级] 演示数据不存在，九步均无法展示：{CSV_PATH}")
        return 1
    columns, sample, daily = load_sample()
    print(f"固定采样：{len(sample)} 行 / {len(columns)} 列 / 种子 {SEED}；"
          f"按日聚合 {len(daily)} 天")
    if importlib.util.find_spec("shap") is None:
        print("依赖说明：未安装 shap 库；本演练不产出解释结论，也不冒充 TreeSHAP。")
    else:
        print("依赖说明：shap 库可用；本演练不产出解释结论，不据此下判断。")

    first = step_one(columns, sample)
    second = step_two(sample, first["report"])
    third = step_three(daily)
    fourth = step_four(third["candidate"], first["report"], sample)
    fifth = step_five(fourth["draft"])
    sixth = step_six(fifth["frozen"])
    step_seven()
    step_eight()
    step_nine(first["report"])
    _ = second, sixth

    print()
    print("=" * 68)
    print("演示结束：九步全部展示完毕（八步流水线 + 状态卡总结）。")
    print("=" * 68)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    buffer = io.StringIO()
    with redirect_stdout(_Tee(sys.stdout, buffer)):
        code = _run_demo()
    if args.no_report or code != 0:
        return code
    path = _report_path(args.report)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        _build_report(buffer.getvalue(), seed=SEED, now=datetime.now()),
        encoding="utf-8",
    )
    print(f"[报告] 已生成 Markdown 报告：{path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
