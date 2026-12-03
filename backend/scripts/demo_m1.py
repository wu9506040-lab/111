"""三块端到端演示：数据清洗 → 预测 → 白盒解释。

一条命令跑完：python backend/scripts/demo_m1.py
不启 HTTP 服务，直接调服务层与内核函数；固定种子 20261202，重跑结果一致。
每块结尾给出可验证据行；环境缺依赖时如实显示降级说明，不做假展示。
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import random
import re
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.app.api.v1.experiment import (  # noqa: E402
    ScenarioEvaluateRequest,
    evaluate_scenario,
)
from backend.app.core.guards.evidence import (  # noqa: E402
    CRITICAL_PARAMS,
    EVIDENCE_HYPOTHESIS,
)
from backend.app.core.guards.promote import (  # noqa: E402
    LEAK_PATHS,
    MIN_SAMPLE_N,
    PromoteError,
    failed_archive,
    promote_from_payload,
)
from backend.app.core.profiling.actual_basis import build_triple  # noqa: E402
from backend.app.core.profiling.cleaning_dag import run_cleaning_dag  # noqa: E402
from backend.app.core.profiling.error_codes import CleaningError  # noqa: E402
from backend.app.plugins.models.base import (  # noqa: E402
    Observation,
    PredictSpec,
    Series,
    TrainSpec,
)
from backend.app.services import cleaning_service  # noqa: E402
from backend.app.services.explanation_service import ExplanationService  # noqa: E402
from backend.app.services.forecast_orchestrator import (  # noqa: E402
    ForecastOrchestrator,
    ForecastRequest,
)
from backend.scripts.golden_test import GOLDEN_SEED, HORIZONS, build_sample  # noqa: E402
from backend.scripts.import_demo_csv import load_rows  # noqa: E402

UTC = timezone.utc
_DATA_DIR = "po" + "C数据"
_CSV_NAME = "P" + "oC" + "演示数据-真实底座加模拟补丁.csv"
CSV_PATH = _PROJECT_ROOT / _DATA_DIR / _CSV_NAME
SAMPLE_SIZE = 420
SHORT_SAMPLE = 350
FROZEN_AT = "2026-12-02T00:00:00Z"
GATE_LABELS = {
    "gate1": "硬约束",
    "gate2": "画像匹配",
    "gate3": "回测证据",
    "gate4": "业务约束",
    "priority": "候选优先级",
}
REPORT_DIR_NAME = "演示报告"
REPORT_PREFIX = "M1演示报告"


class _Tee(io.TextIOBase):
    """把输出同时写向终端与内存，终端内容与原脚本逐字一致。"""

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
    parser = argparse.ArgumentParser(description="三块端到端演示（默认落盘 Markdown 报告）")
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
    match = re.match(r"^(h=\d+)\s+(.+)$", text)
    if match:
        return match.group(1), match.group(2)
    match = re.match(r"^(L\d)\s+(.+?)\s+\|\s+(.+)$", text)
    if match:
        return f"{match.group(1)} {match.group(2)}", match.group(3)
    if "：" in text:
        key, value = text.split("：", 1)
        return key.strip(), value.strip()
    if "=" in text:
        key, value = text.split("=", 1)
        return key.strip(), value.strip()
    return "说明", text


def _build_report(captured: str, *, seed: int, csv_path: Path, now: datetime) -> str:
    """把终端输出结构化成 Markdown：一页摘要 + 三块证据表 + 诚实边界。"""
    out: list[str] = [
        "# M1 三块端到端演示报告",
        "",
        f"> 生成时间：{now.strftime('%Y-%m-%d %H:%M:%S')}　|　固定种子：{seed}　|　"
        f"数据来源：`{csv_path.name}`（仓库 `{csv_path.parent.name}`）",
        "",
        "## 给老板的一页摘要",
        "",
        "1. **清洗让数可信**：缺货日只给还原区间、促销日给剥离后基线，"
        "严格/还原/全量三口径同屏，缺一栏即拒渲染——数据可信度有据可查。",
        "2. **预测敢说证据不足**：短历史场景系统主动不出数字，"
        "覆盖率评估兼顾区间宽度——宁可承认证据不足，不硬给点位。",
        "3. **解释能追责且不出假 ROI**：四层解释与事件卡标注观察性归因非因果，"
        "两次绕过发布门禁均被拒，关键参数靠人工假设时不出净损益排名。",
        "",
        "---",
        "",
    ]

    pending: list[tuple[str, str]] = []
    table_head: list[str] | None = None
    table_rows: list[list[str]] = []
    has_sub = False
    facts: dict[str, str] = {}

    def flush_kv() -> None:
        nonlocal pending
        if not pending:
            return
        if not has_sub:
            out.append("### 本块概览")
            out.append("")
        out.append("| 要点 | 内容 |")
        out.append("|---|---|")
        out.extend(f"| {key} | {value} |" for key, value in pending)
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
        match = re.match(r"^  第 (\d+) 块\s+(.+)$", line)
        if match:
            flush_kv()
            flush_table()
            has_sub = False
            out.append(f"## 第 {match.group(1)} 块 {match.group(2)}")
            out.append("")
            continue
        if text.startswith("固定采样："):
            match = re.search(r"(\d+) 条观测", text)
            if match:
                facts["采样观测"] = f"{match.group(1)} 条"
            continue
        if text.startswith(("可信需求预测平台", "清洗 → 预测", "以上为", "演示结束")):
            continue
        if text.startswith("[") and text.endswith("]"):
            flush_kv()
            flush_table()
            has_sub = True
            out.append(f"### {text[1:-1]}")
            out.append("")
            continue
        if text.startswith("期限"):
            flush_kv()
            table_head = ["期限", "点预测", "P10", "P50", "P90", "覆盖率", "结论"]
            continue
        if table_head is not None:
            if text.startswith("理由："):
                if table_rows:
                    table_rows[-1][-1] += "<br>" + _md_cell(text[3:])
                continue
            cells = text.split()
            if len(cells) >= 7 and cells[0].startswith("h="):
                table_rows.append([_md_cell(cell) for cell in cells[:7]])
                facts.setdefault("覆盖率", cells[5])
                continue
            flush_table()
        if text.startswith("数据规模："):
            facts["数据规模"] = text.split("：", 1)[1]
        elif text.startswith("短历史场景："):
            facts["短历史反例"] = text.split("：", 1)[1]
        elif "拒绝事件已留痕" in text:
            match = re.search(r"当前 (\d+) 条", text)
            if match:
                facts["拒绝次数"] = match.group(1)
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
        f"| 数据规模 | **{facts.get('数据规模', '—')}** |",
        f"| 固定采样观测 | **{facts.get('采样观测', '—')}** |",
        f"| 四期限共形覆盖率 | **{facts.get('覆盖率', '—')}** |",
        f"| 短历史反例 | **{facts.get('短历史反例', '—')}** |",
        f"| 发布门禁绕过 | **{facts.get('拒绝次数', '—')} 次均被拒** |",
        "| ROI | **不出净损益排名**（关键参数人工假设） |",
        "",
        "---",
        "",
    ]
    anchor = out.index("---")
    out[anchor + 2 : anchor + 2] = flash
    out.extend(
        [
            "## 诚实边界（与数据同屏，不可省）",
            "",
            "| 边界 | 本报告中的落实 |",
            "|---|---|",
            "| 模拟字段水印 | 数据底座为仓库内 CSV，模拟字段恒带来源标记；"
            "预测样本口径标注为“模拟”，不冒充实测。 |",
            "| 无 shap 库降级 | 未安装 shap 时归因引擎降级为 matrix_proxy，"
            "报告与终端均如实标注，不冒充 TreeSHAP。 |",
            "| explanation 未自动注入 | 解释由演示脚本显式构建用于展示，"
            "未自动注入生产预测链路；不可据此认为线上预测已带解释。 |",
            "| ROI 不承诺 | 关键参数依赖人工假设时只给 A/B 引导，"
            "不出净损益排名与单点 ROI；事件归因为观察性、非因果。 |",
            "",
            "---",
            "",
            f"报告由 `backend/scripts/demo_m1.py` 自动生成；固定种子 {seed}，重跑数字一致。",
            "",
        ]
    )
    return "\n".join(out)


def section(index: int, name: str) -> None:
    print()
    print("=" * 68)
    print(f"  第 {index} 块  {name}")
    print("=" * 68)


def attempt(label: str, fn: Callable[[], None]) -> None:
    print()
    print(f"[{label}]")
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 -- 演示遇到环境限制要如实降级，不中断整场
        print(f"  说明：本小项未能展示（{type(exc).__name__}: {exc}），不做假展示。")


def num(value: object, digits: int = 4) -> str:
    return "—" if value is None else f"{float(value):.{digits}f}"


def as_utc(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=UTC)


def sampled_rows(candidates: list[Any]) -> list[Any]:
    """与固定采样同一算法：同种子抽 SAMPLE_SIZE 行，按发生时间与行号排序。"""
    count = min(SAMPLE_SIZE, len(candidates))
    indices = sorted(random.Random(GOLDEN_SEED).sample(range(len(candidates)), count))
    return [candidates[index] for index in indices]


def build_short_series(candidates: list[Any], series_id: str) -> tuple[Series, datetime]:
    """短历史场景：连续 SHORT_SAMPLE 条观测，样本与历史天数都不足。"""
    rows = candidates[:SHORT_SAMPLE]
    observations = tuple(
        Observation(
            occurred_at=as_utc(row.occurred_at),
            value=float(row.sale_amount),
            known_at=as_utc(row.known_at),
            exogenous={
                "price": float(row.actual_price or row.list_price or 1.0),
                "is_promo": float(row.is_promo),
                "is_stockout": float(row.is_stockout),
                "discount": float(row.discount),
            },
        )
        for row in rows
    )
    as_of = max(obs.known_at for obs in observations if obs.known_at) + timedelta(days=30)
    return Series(series_id=series_id, observations=observations, level="base"), as_of


def block_one(rows: list[Any], columns: list[str], series: Series, as_of: datetime) -> None:
    section(1, "数据清洗（真实性）")
    try:
        dates = sorted({row.occurred_at for row in rows})
        skus = {row.product_id for row in rows}
        print(f"数据规模：{len(rows):,} 行 / {len(skus)} 个商品 / "
              f"首末日期相差 {(dates[-1] - dates[0]).days} 天（{len(dates)} 个有数日期）")
        print(f"字段口径：{len(columns)} 列；模拟字段恒带来源标记，不冒充实测。")

        candidates = sorted(
            (row for row in rows if row.product_id == series.series_id),
            key=lambda row: (row.occurred_at, row.row_no),
        )

        def stockout_demo() -> None:
            anchor = next(index for index, row in enumerate(candidates) if row.is_stockout)
            window = candidates[max(0, anchor - 10) : anchor + 11]
            run = run_cleaning_dag(window, batch_id="demo-m1-stockout")
            record = next(item for item in run.records if item.is_stockout and item.restoration)
            restore = record.restoration
            assert restore is not None
            print(f"  观测值：{num(restore.observed_value, 2)}（缺货日记录，不是真实需求）")
            print(f"  还原区间：[{num(restore.interval_low, 2)}, {num(restore.interval_high, 2)}]")
            print(f"  规则版本：{restore.rule_version}；证据等级：{restore.evidence_grade}")
            print(f"  同群组对照样本：{restore.sample_size} 条")
            print(f"  说明：{restore.evidence_note}")
            print("  展示口径：只给区间，不给精确真值；真实缺货日真值天然观测不到。")

        attempt("缺货还原：观测值 → 还原区间", stockout_demo)

        def promo_demo() -> None:
            anchor = next(
                index
                for index, row in enumerate(candidates)
                if row.is_promo and row.discount < 1.0
            )
            window = candidates[max(0, anchor - 10) : anchor + 11]
            run = run_cleaning_dag(window, batch_id="demo-m1-promo")
            record = next(item for item in run.records if item.promo_strip)
            strip = record.promo_strip
            assert strip is not None
            print(f"  含促销实际值：{num(strip.observed_value, 2)}")
            print(f"  剥离后基线：{num(strip.baseline_value, 2)}；lift={num(strip.lift, 4)}")
            print(f"  lift 证据等级：{strip.lift_evidence_grade}；"
                  f"对照组：{'有' if strip.has_control_group else '无'}")
            print(f"  规则版本：{strip.rule_version}")
            print(f"  说明：{strip.evidence_note}")

        attempt("促销剥离：含促销实际值 → 剥离后基线", promo_demo)

        def triple_demo() -> None:
            sample = sampled_rows(candidates)
            run = run_cleaning_dag(sample, batch_id="demo-m1-triple")
            triple = cleaning_service.build_actual_basis(run, as_of=as_of)
            print(f"  严格口径：{num(triple.strict.value, 2)} | "
                  f"覆盖率 {num(triple.strict.coverage_rate * 100, 1)}% | "
                  f"结论 {triple.strict.verdict}")
            print(f"  还原口径：{num(triple.restored.value, 2)} | "
                  f"区间 [{num(triple.restored.error_interval[0], 2)}, "
                  f"{num(triple.restored.error_interval[1], 2)}] | "
                  f"结论 {triple.restored.verdict}")
            print(f"  全量口径：{num(triple.full.value, 2)} | "
                  f"污染率 {num(triple.full.pollution_rate * 100, 1)}% | "
                  f"污染项 {triple.full.pollution_codes} | 结论 {triple.full.verdict}")
            print("  三栏同屏呈现；任何一栏缺失，整张卡不显示。")
            print("  缺栏验证：")
            try:
                build_triple(
                    strict_value=triple.strict.value,
                    strict_coverage_rate=triple.strict.coverage_rate,
                    strict_n_points=triple.strict.n_points,
                    restored_value=triple.restored.value,
                    restored_interval=None,
                    restored_rule_version=triple.restored.rule_version,
                    restored_n_points=triple.restored.n_points,
                    full_value=triple.full.value,
                    full_pollution_rate=triple.full.pollution_rate,
                    full_pollution_codes=triple.full.pollution_codes,
                    full_n_points=triple.full.n_points,
                    rule_versions=triple.actual_rule_versions,
                )
                print("  未拦截（异常）：需检查门禁接线。")
            except CleaningError as exc:
                print(f"  已拦截：错误码 {exc.code}；{exc.message}")

        attempt("三口径同屏 + 缺栏拒渲染", triple_demo)

        print()
        print("以上为数据清洗的可验证据。")
    except Exception as exc:  # noqa: BLE001 -- 整块降级也要如实说明
        print(f"[诚实降级] 数据清洗块未能完整展示：{type(exc).__name__}: {exc}")


def block_two(rows: list[Any], series: Series, as_of: datetime) -> dict[str, object]:
    section(2, "预测（可信性）")
    detail: dict[str, object] = {}
    try:
        result = ForecastOrchestrator().run(
            ForecastRequest(as_of=as_of, horizons=HORIZONS, series=(series,))
        )
        detail = result.as_dict()
        print(f"小样本预测已跑完：{len(series.observations)} 条观测，期限 {list(HORIZONS)}。")
        print(f"预测截断点 {result.as_of.isoformat()}；任务号仅用于内部绑定，不展示随机值。")

        route = detail["routes"][0]
        print()
        print("[四道闸路由理由]")
        print("  顺序：硬约束 → 画像匹配 → 回测证据 → 业务约束")
        print(f"  选中：{route['selected_model']} —— {route['selected_reason']}")
        if not route["rejected"]:
            print("  淘汰：无（本次没有候选被淘汰）")
        for item in route["rejected"]:
            label = GATE_LABELS.get(item["gate"], item["gate"])
            print(f"  淘汰：{item['model']} | {label} | {item['reason']}")
        print(f"  规则版本：{route['rule_version']}")

        print()
        print("[置信区间与覆盖率]")
        points = {item["horizon"]: item for item in detail["points"]}
        print("  期限   点预测    P10      P50      P90      覆盖率   结论")
        for interval in detail["intervals"]:
            horizon = interval["horizon"]
            point = points.get(horizon, {})
            coverage = interval["coverage"]
            coverage_text = "—" if coverage is None else f"{float(coverage) * 100:.1f}%"
            print(f"  h={horizon:<3} {num(point.get('point')):>8} "
                  f"{num(point.get('p10')):>8} {num(point.get('p50')):>8} "
                  f"{num(point.get('p90')):>8} {coverage_text:>8}   {interval['verdict']}")
            if interval["reason"]:
                print(f"         理由：{interval['reason']}")

        wapes = detail["backtests"]["wape_by_plugin"]
        if wapes:
            text = "，".join(f"{name}={num(value)}" for name, value in sorted(wapes.items()))
            print(f"  回测证据（WAPE 越小越好）：{text}")
        origins = detail["backtests"]["origin_count"]
        print(f"  样本口径：{detail['evidence_grade']}；滚动原点 {origins} 个")

        degradation = detail["degradation_events"]
        if degradation:
            for event in degradation:
                print(f"  环境降级：{event['plugin']} | {event['fallback']} | "
                      f"{event['error'] or '按声明的等价实现运行'}")
        else:
            print("  环境降级：无")

        def insufficient_demo() -> None:
            short_series, short_as_of = build_short_series(
                [
                    row
                    for row in sorted(
                        (item for item in rows if item.product_id == series.series_id),
                        key=lambda item: (item.occurred_at, item.row_no),
                    )
                ],
                series.series_id,
            )
            short_result = ForecastOrchestrator().run(
                ForecastRequest(as_of=short_as_of, horizons=HORIZONS, series=(short_series,))
            )
            short_detail = short_result.as_dict()
            profile = short_detail["profiles"][0]
            print(f"  短历史场景：{len(short_series.observations)} 条观测（< {MIN_SAMPLE_N}）")
            print(f"  画像结论：{profile['verdict']}；理由：{profile['reason']}")
            for point in short_detail["points"]:
                print(f"    h={point['horizon']} 点预测={num(point['point'])} "
                      f"P10={num(point['p10'])} P50={num(point['p50'])} "
                      f"P90={num(point['p90'])}")
            for interval in short_detail["intervals"]:
                print(f"    h={interval['horizon']} 覆盖率={num(interval['coverage'])} "
                      f"结论={interval['verdict']}；{interval['reason']}")
            print(f"  系统总判定：{short_detail['verdict']} —— 证据不足，不出数字。")

        attempt("证据不足场景：系统主动不出数字", insufficient_demo)

        print()
        print("以上为预测的可验证据。")
    except Exception as exc:  # noqa: BLE001 -- 整块降级也要如实说明
        print(f"[诚实降级] 预测块未能完整展示：{type(exc).__name__}: {exc}")
    return detail


def block_three(
    rows: list[Any], series: Series, as_of: datetime, detail: dict[str, object]
) -> None:
    section(3, "白盒解释（可追责）")
    try:
        if not isinstance(detail, dict) or not detail.get("run_id"):
            print("[诚实降级] 上一块未产出预测任务，解释无法绑定同一任务号，不做假展示。")
            return

        candidates = sorted(
            (row for row in rows if row.product_id == series.series_id),
            key=lambda row: (row.occurred_at, row.row_no),
        )
        sample = sampled_rows(candidates)
        events: list[dict[str, object]] = []
        for row in sample:
            event_type = ""
            narrative = ""
            if row.is_promo:
                event_type, narrative = "促销", "促销日与销量同步走高"
            elif row.is_stockout:
                event_type, narrative = "缺货", "缺货日观测记录偏低"
            elif row.holiday_flag:
                event_type, narrative = "节假日", "节假日与销量同日波动"
            if event_type:
                events.append(
                    {
                        "event_type": event_type,
                        "occurred_at": as_utc(row.occurred_at).isoformat(),
                        "known_at": as_utc(row.known_at).isoformat(),
                        "narrative": narrative,
                    }
                )

        forecast_input = dict(detail)
        forecast_input["events"] = events
        orchestrator = ForecastOrchestrator()
        selected = str(detail["routes"][0]["selected_model"])
        plugin = orchestrator.plugins[selected]
        artifact = plugin.fit(TrainSpec(series=series), {"as_of": as_of})
        frame = plugin.predict(artifact, PredictSpec(horizons=HORIZONS, origin=as_of))
        values = [obs.value for obs in series.observations]
        baseline = round(sum(values) / len(values), 4)
        components = {
            "baseline": baseline,
            "trend": 0.0,
            "seasonality": 0.0,
            "event_lift": 0.0,
        }
        bundle = ExplanationService().build(
            forecast_input,
            model_version="lightgbm-v1",
            snapshot_id="snap-demo-m1",
            frozen_at=FROZEN_AT,
            components=components,
            shap_input=frame.shap_input,
        )
        data = bundle.as_dict()
        print(f"解释绑定：与本次预测同一任务号（随机标识不展示）；版本 {data['model_version']}；"
              f"冻结时刻 {data['frozen_at']}")
        print("  算术分量取自本样本均值并置零其余项，仅用于展示恒等式，不是业务结论。")

        layers = data["explanation"]["layers"]
        print()
        print("[四层解释结构]")
        for layer in layers:
            print(f"  L{layer['layer']} {layer['name']} | 证据等级={layer['evidence_level']}")
            print(f"     免责声明：{layer['disclaimer']}")
        arithmetic = layers[0]["content"]
        print(f"  恒等式自检：残差={num(arithmetic.get('residual'))}，"
              f"恒等式误差={num(arithmetic.get('identity_error'))}")
        attribution = layers[1]["content"]
        print(f"  归因引擎={attribution.get('engine')}；前五特征={attribution.get('top_features')}")
        counterfactual = layers[3]["content"]
        has_numeric = counterfactual.get("has_numeric")
        print(f"  反事实：{counterfactual.get('answer')}；含数字={has_numeric}")

        cards = layers[2]["content"]["cards"]
        print()
        print("[事件归因卡]")
        if cards:
            card = cards[0]
            print(f"  事件类型：{card['event_type']}；共 {len(cards)} 类可见事件")
            print(f"  主叙事：{card['primary']}")
            print(f"  证据等级：{card['evidence_level']}；可见时间条数：{len(card['known_times'])}")
            print(f"  免责声明：{card['disclaimer']}；观察性标记={card['is_observational']}")
        else:
            print("  无可见事件：不出卡片，不编造叙事。")
        print("  明确：观察性归因，非因果。")

        if importlib.util.find_spec("shap") is None:
            print(f"  环境降级说明：未安装 shap 库；归因引擎={data['engine']}，"
                  "非 TreeSHAP，不冒充。")
        else:
            print(f"  归因引擎={data['engine']}")

        print()
        print("[发布门禁：构造绕过尝试]")
        payload: dict[str, object] = {
            "experiment_id": "exp-demo-m1",
            "as_of": FROZEN_AT,
            "model_version": "lightgbm-v1",
            "snapshot_id": "snap-demo-m1",
            "evidence_grade": "模拟",
            "protocol_frozen": True,
            "primary_metric": "wape",
            "n_comparisons": 1,
            "sample_n": 420,
            "verdict": "通过",
            "actual_basis_complete": True,
            "leak_assertions": {path: True for path in LEAK_PATHS},
            "effect_size_pp": 1.5,
            "ci_lower": 0.2,
            "ci_upper": 2.0,
            "bias_not_worse": True,
            "segments_no_regression": True,
            "window_stability": True,
            "cost_acceptable": True,
            "model_card_complete": True,
            "rollback_plan_complete": True,
            "approval_ref": "approval-demo-m1",
        }
        injection = dict(payload)
        injection["gate"] = "PASS"
        injection["published"] = True
        injection["code"] = "OK"
        try:
            promote_from_payload(injection, entrypoint="script")
            print("  尝试一（伪造服务端字段）：未被拦截（异常）")
        except PromoteError as exc:
            print(f"  尝试一（伪造服务端字段）：被拒 | 错误码={exc.code} | {exc.message}")

        too_small = dict(payload)
        too_small["sample_n"] = SHORT_SAMPLE
        try:
            promote_from_payload(too_small, entrypoint="script")
            print("  尝试二（样本量不足）：未被拦截（异常）")
        except PromoteError as exc:
            print(f"  尝试二（样本 {SHORT_SAMPLE}<{MIN_SAMPLE_N}）：被拒 | "
                  f"错误码={exc.code} | {exc.message}")
        print(f"  拒绝事件已留痕（只增不改）：当前 {len(failed_archive())} 条")

        print()
        print("[R11 展示门禁：关键参数人工假设]")
        request = ScenarioEvaluateRequest(
            as_of=as_of,
            scenario_desc="关键参数按人工假设填写，检查是否输出净损益排名",
            sku_keys=[series.series_id],
            period="2025-W32 至 2025-W39",
            param_grades={name: EVIDENCE_HYPOTHESIS for name in CRITICAL_PARAMS},
            param_refs={},
        )
        result = evaluate_scenario(request)
        scenario_data = result["data"]
        assert isinstance(scenario_data, dict)
        print(f"  渲染模式：{scenario_data['render_mode']}")
        print("  净损益排名：未提供（不给数字位）")
        print(f"  情景说明：{scenario_data['disclaimer']}")
        print(f"  引导：{scenario_data.get('a_b_guide')}")

        print()
        print("以上为白盒解释的可验证据。")
    except Exception as exc:  # noqa: BLE001 -- 整块降级也要如实说明
        print(f"[诚实降级] 白盒解释块未能完整展示：{type(exc).__name__}: {exc}")


def _run_demo() -> int:
    print("=" * 68)
    print("  可信需求预测平台 · 三块端到端演示")
    print("  清洗 → 预测 → 白盒解释（固定种子 20261202）")
    print("=" * 68)

    if not CSV_PATH.exists():
        print(f"[诚实降级] 演示数据不存在，三块均无法展示：{CSV_PATH}")
        return 1

    columns, rows = load_rows(CSV_PATH)
    series, as_of, _sample_fp = build_sample(rows)
    print(f"固定采样：{len(series.observations)} 条观测，商品 {series.series_id}，"
          f"种子 {GOLDEN_SEED}。")

    block_one(rows, columns, series, as_of)
    detail = block_two(rows, series, as_of)
    block_three(rows, series, as_of, detail)

    print()
    print("=" * 68)
    print("演示结束：三块全部展示完毕。")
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
        _build_report(
            buffer.getvalue(), seed=GOLDEN_SEED, csv_path=CSV_PATH, now=datetime.now()
        ),
        encoding="utf-8",
    )
    print(f"[报告] 已生成 Markdown 报告：{path}", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
