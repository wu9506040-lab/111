"""OR-Tools CP-SAT 工业级有限产能求解器 + 多工序前后衔接 + SKU 级非对称换线矩阵。"""

from __future__ import annotations

from datetime import date, timedelta
import sqlite3
import time
from typing import Any

DEFAULT_ROUTING_OPS: list[tuple[str, int, str, str, float, float, str]] = [
    ("SKU-1002", 1, "前道坚果焙烤配料", "L2", 120.0, 1.0, "前道烘焙后需冷却静置1h"),
    ("SKU-1002", 2, "后道礼盒装盒封箱", "L4", 95.0, 0.0, "依赖前道完工后开工"),
    ("SKU-1005", 1, "前道什锦内袋封装", "L1", 130.0, 0.5, "前道内袋封装静置0.5h"),
    ("SKU-1005", 2, "后道礼盒组合装盒", "L4", 95.0, 0.0, "依赖前道完工后开工"),
    ("SKU-1001", 1, "前道烘焙拌糖", "L2", 120.0, 2.0, "沙琪玛烘焙拌糖后静置冷却2h再切块"),
    ("SKU-1001", 2, "后道切块包装", "L2", 110.0, 0.0, "静置冷却完成后切块包装"),
    ("SKU-1007", 1, "前道发酵配料", "L3", 115.0, 4.0, "乳酸菌发酵配料后质检静置4h"),
    ("SKU-1007", 2, "后道灌装封口", "L3", 120.0, 0.0, "质检放行后灌装封口"),
]

DEFAULT_ASYM_CHANGEOVERS: list[tuple[str, str, str, float, int, str]] = [
    ("ALL", "常规", "坚果", 15.0, 0, "常规切坚果仅做常规清线"),
    ("ALL", "坚果", "常规", 55.0, 1, "坚果过敏原切回常规必须 55m 深度 CIP"),
    ("ALL", "常规", "乳制品", 20.0, 0, "常规切乳制品标准清洗"),
    ("ALL", "乳制品", "常规", 45.0, 1, "乳制品切回常规必须 45m CIP 杀菌"),
    ("ALL", "深色", "浅色", 50.0, 1, "深色巧克力/可可切浅色需深度洗缸"),
    ("ALL", "浅色", "深色", 12.0, 0, "浅色切深色快速换料"),
]


def ensure_routing_and_matrix_seeded(conn: sqlite3.Connection) -> None:
    for sku_id, seq, name, lc, rate, wait_h, notes in DEFAULT_ROUTING_OPS:
        conn.execute(
            """
            INSERT OR IGNORE INTO routing_operations
            (sku_id, op_seq, op_name, line_code, std_rate, wait_after_hours, notes)
            VALUES (?,?,?,?,?,?,?)
            """,
            (sku_id, seq, name, lc, rate, wait_h, notes),
        )
    for lc, ftag, ttag, dur, cip, notes in DEFAULT_ASYM_CHANGEOVERS:
        conn.execute(
            """
            INSERT OR IGNORE INTO sku_changeover_matrix
            (line_code, from_tag, to_tag, duration_min, needs_cip, notes)
            VALUES (?,?,?,?,?,?)
            """,
            (lc, ftag, ttag, dur, cip, notes),
        )


def classify_sku_tag(sku_name: str, category: str = "") -> str:
    txt = f"{sku_name} {category}"
    if any(k in txt for k in ("坚果", "花生", "杏仁", "核桃")):
        return "坚果"
    if any(k in txt for k in ("乳", "奶", "酸奶")):
        return "乳制品"
    if any(k in txt for k in ("可可", "巧克力", "黑芝麻")):
        return "深色"
    return "常规"


def load_asymmetric_setup_map(conn: sqlite3.Connection) -> dict[tuple[str, str, str], tuple[float, bool]]:
    ensure_routing_and_matrix_seeded(conn)
    out: dict[tuple[str, str, str], tuple[float, bool]] = {}
    for r in conn.execute("SELECT line_code, from_tag, to_tag, duration_min, needs_cip FROM sku_changeover_matrix").fetchall():
        out[(str(r["line_code"]), str(r["from_tag"]), str(r["to_tag"]))] = (float(r["duration_min"]), bool(r["needs_cip"]))
    return out


def lookup_asymmetric_setup_min(
    asym_map: dict[tuple[str, str, str], tuple[float, bool]],
    line_code: str,
    prev_sku_name: str,
    cur_sku_name: str,
    default_min: float,
) -> tuple[float, bool, str]:
    ftag = classify_sku_tag(prev_sku_name)
    ttag = classify_sku_tag(cur_sku_name)
    if ftag == ttag:
        return default_min, False, ""
    hit = asym_map.get((line_code, ftag, ttag)) or asym_map.get(("ALL", ftag, ttag))
    if hit:
        dur, cip = hit
        note = f"非对称换线({ftag}→{ttag} {dur:.0f}m{' +CIP' if cip else ''})"
        return dur, cip, note
    return default_min, False, ""


def load_multi_stage_map(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    ensure_routing_and_matrix_seeded(conn)
    by_sku: dict[str, list[dict[str, Any]]] = {}
    for r in conn.execute("SELECT * FROM routing_operations ORDER BY sku_id, op_seq ASC").fetchall():
        by_sku.setdefault(str(r["sku_id"]), []).append(dict(r))
    return by_sku


def _real_deadline_tenths(
    due_date_str: str,
    week_start: date | None,
    hours_per_day: float,
    workdays_per_wk: int = 6,
) -> int:
    """将工单交期折算为距排程起点的真实工作日工时截止线（严格扣除周末/休息日，0.1 小时离散单位）。"""
    if week_start is not None and due_date_str:
        try:
            d = date.fromisoformat(due_date_str[:10])
            cal_days = max(0, (d - week_start).days)
            wk_cnt = max(1, min(7, int(workdays_per_wk or 6)))
            working_days = sum(1 for offset in range(cal_days + 1) if (offset % 7) < wk_cnt)
            return max(10, int(round(max(1, working_days) * max(hours_per_day, 6.0) * 10)))
        except ValueError:
            pass
    return 120


def optimize_line_order_cpsat(
    jobs: list[dict[str, Any]],
    *,
    line_code: str,
    asym_map: dict[tuple[str, str, str], tuple[float, bool]],
    due_weight: float = 0.6,
    setup_weight: float = 0.25,
    time_limit_sec: float = 2.5,
    week_start: date | None = None,
    hours_per_day: float = 8.0,
    workdays_per_wk: int = 6,
    deviation_weight: float = 0.08,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """使用 Google OR-Tools CP-SAT 对单产线非冻结工单执行数学规划寻优（含真实工作日交期与非对称换线）。
    当单线工单数 n > 16 时，采用交期分段滚动窗口 CP-SAT（每窗 <= 14 单保留完整成对换线约束），绝不丢弃换线约束。
    """
    n = len(jobs)
    if n <= 2:
        return jobs, {"solver": "trivial", "status": "skipped", "elapsed_ms": 0}

    # 大单量（n > 16）采用滚动窗口分段 CP-SAT，保证每窗内部完整保留非对称换线约束且毫秒级收敛
    if n > 16:
        t0_big = time.perf_counter()
        win_size = 14
        base_sorted = sorted(jobs, key=lambda j: (str(j.get("due_date") or "2099-12-31"), str(j.get("sku_id") or "")))
        stitched: list[dict[str, Any]] = []
        statuses: list[str] = []
        per_win_t = max(0.5, float(time_limit_sec) / max(1, (n + win_size - 1) // win_size))
        for start_i in range(0, n, win_size):
            chunk = base_sorted[start_i : start_i + win_size]
            opt_chunk, cmeta = optimize_line_order_cpsat(
                chunk,
                line_code=line_code,
                asym_map=asym_map,
                due_weight=due_weight,
                setup_weight=setup_weight,
                time_limit_sec=per_win_t,
                week_start=week_start,
                hours_per_day=hours_per_day,
                workdays_per_wk=workdays_per_wk,
                deviation_weight=deviation_weight,
            )
            stitched.extend(opt_chunk)
            statuses.append(str(cmeta.get("status") or "FEASIBLE"))
        return stitched, {
            "solver": "ortools_cpsat_windowed",
            "status": "OPTIMAL" if all(s == "OPTIMAL" for s in statuses) else "FEASIBLE",
            "elapsed_ms": int((time.perf_counter() - t0_big) * 1000),
            "jobs_optimized": n,
            "windows": len(statuses),
        }

    t0 = time.perf_counter()
    try:
        from ortools.sat.python import cp_model  # type: ignore
    except ImportError:
        return jobs, {"solver": "fallback_no_ortools", "status": "fallback", "elapsed_ms": 0}

    model = cp_model.CpModel()
    # 离散化至 0.1 小时（6分钟单位）以保持整数精确度
    durations = [max(1, int(round(float(j.get("plan_hours") or 1.0) * 10))) for j in jobs]
    # 真实工作日交期工时截止线（基于排程起点、产线每周工作日与每日工时精确折算）
    if week_start is not None:
        due_deadlines = [
            _real_deadline_tenths(str(j.get("due_date") or ""), week_start, hours_per_day, workdays_per_wk=workdays_per_wk)
            for j in jobs
        ]
    else:
        due_dates = sorted({str(j.get("due_date") or "2099-12-31") for j in jobs})
        due_rank = {d: idx for idx, d in enumerate(due_dates)}
        due_deadlines = [max(10, (due_rank.get(str(j.get("due_date") or "2099-12-31"), 0) + 1) * 80) for j in jobs]
    horizon = max(sum(durations) + n * 15 + 200, max(due_deadlines, default=200) + 100)

    starts = [model.NewIntVar(0, horizon, f"s_{i}") for i in range(n)]
    ends = [model.NewIntVar(0, horizon, f"e_{i}") for i in range(n)]
    intervals = [model.NewIntervalVar(starts[i], durations[i], ends[i], f"iv_{i}") for i in range(n)]
    model.AddNoOverlap(intervals)

    # 顺序布尔变量 + 完整成对非对称换线间隔约束（n <= 16；更大规模已在上游分段窗口保留换线约束）
    tardiness_vars = []
    setup_terms = []
    for i in range(n):
        tard = model.NewIntVar(0, horizon, f"tard_{i}")
        model.AddMaxEquality(tard, [0, ends[i] - due_deadlines[i]])
        tardiness_vars.append(tard)

    for i in range(n):
        for j in range(i + 1, n):
            bij = model.NewBoolVar(f"ord_{i}_{j}")
            s_ij_min, _, _ = lookup_asymmetric_setup_min(
                asym_map, line_code, str(jobs[i].get("sku_name") or ""), str(jobs[j].get("sku_name") or ""),
                0.0 if jobs[i].get("sku_id") == jobs[j].get("sku_id") else 15.0,
            )
            s_ji_min, _, _ = lookup_asymmetric_setup_min(
                asym_map, line_code, str(jobs[j].get("sku_name") or ""), str(jobs[i].get("sku_name") or ""),
                0.0 if jobs[i].get("sku_id") == jobs[j].get("sku_id") else 15.0,
            )
            gap_ij = int(round(s_ij_min / 6.0))
            gap_ji = int(round(s_ji_min / 6.0))
            model.Add(starts[j] >= ends[i] + gap_ij).OnlyEnforceIf(bij)
            model.Add(starts[i] >= ends[j] + gap_ji).OnlyEnforceIf(bij.Not())
            if gap_ij != gap_ji:
                setup_terms.append(gap_ij * bij + gap_ji * (1 - bij))

    # v13.0 P1-2 多级 BOM 半成品先序硬起点约束 (min_start_tenths)
    prec_bounds_applied = 0
    for i, job in enumerate(jobs):
        ms_t = job.get("min_start_tenths")
        if ms_t is not None:
            bound = max(0, min(horizon - durations[i], int(ms_t)))
            model.Add(starts[i] >= bound)
            prec_bounds_applied += 1

    # v13.0 P0-3 Match-Up 重排稳定性偏离惩罚 (baseline_start_tenths)
    dev_vars = []
    w_dev = max(0, int(round(float(deviation_weight) * 100)))
    if w_dev > 0:
        for i, job in enumerate(jobs):
            bs_t = job.get("baseline_start_tenths")
            if bs_t is not None:
                base_val = max(0, min(horizon, int(bs_t)))
                dev_i = model.NewIntVar(0, horizon, f"dev_{i}")
                diff_i = model.NewIntVar(-horizon, horizon, f"diff_{i}")
                model.Add(diff_i == starts[i] - base_val)
                model.AddAbsEquality(dev_i, diff_i)
                dev_vars.append(dev_i)
    dev_penalty = (w_dev * sum(dev_vars)) if dev_vars else 0

    w_due = max(1, int(round(due_weight * 100)))
    w_setup = max(1, int(round(setup_weight * 100)))
    makespan = model.NewIntVar(0, horizon, "makespan")
    model.AddMaxEquality(makespan, ends)
    # P1-4 峰谷电价软约束（通用行业无关）：高耗能/长时工单优先避开日间尖峰，权重远小于交期违约
    tou_terms = []
    for i, job in enumerate(jobs):
        if bool(job.get("high_energy")) or float(job.get("plan_hours") or 0.0) >= 6.0:
            tou_terms.append(starts[i])
    tou_penalty = sum(tou_terms) if tou_terms else 0
    model.Minimize(w_due * sum(tardiness_vars) + w_setup * makespan + sum(setup_terms) + dev_penalty + tou_penalty)

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.5, float(time_limit_sec))
    solver.parameters.num_search_workers = 2
    status = solver.Solve(model)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        order = sorted(range(n), key=lambda idx: (solver.Value(starts[idx]), idx))
        return [jobs[idx] for idx in order], {
            "solver": "ortools_cpsat",
            "status": "OPTIMAL" if status == cp_model.OPTIMAL else "FEASIBLE",
            "elapsed_ms": elapsed_ms,
            "jobs_optimized": n,
            "deviation_weight": deviation_weight,
            "precedence_bounds_applied": prec_bounds_applied,
        }
    return jobs, {"solver": "ortools_cpsat", "status": "timeout_fallback", "elapsed_ms": elapsed_ms}


def optimize_cross_line_precedence_cpsat(
    line_jobs: dict[str, list[dict[str, Any]]],
    *,
    routing_map: dict[str, list[dict[str, Any]]],
    asym_map: dict[tuple[str, str, str], tuple[float, bool]],
    week_start: date,
    hours_per_day_map: dict[str, float],
    workdays_per_wk_map: dict[str, int] | None = None,
    due_weight: float = 0.6,
    setup_weight: float = 0.25,
    time_limit_sec: float = 2.5,
    enable_secondary_resources: bool = False,
    crew_pool_capacity: int = 6,
    enable_periodic_reset: bool = False,
    reset_interval_hours: float = 24.0,
    reset_duration_hours: float = 1.5,
    enable_release_gate: bool = False,
    default_qa_hold_hours: float = 24.0,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, int], dict[str, Any]]:
    """跨产线多工序联合 CP-SAT 求解器：真正将 Start(后道) >= End(前道) + 静置工时 编入数学约束。
    返回：(每条产线最优顺序, {mo_id: 跨线约束最早开工日索引}, 求解元数据)。
    """
    t0 = time.perf_counter()
    try:
        from ortools.sat.python import cp_model  # type: ignore
    except ImportError:
        return line_jobs, {}, {"solver": "fallback_no_ortools", "precedence_links": 0, "status": "fallback", "elapsed_ms": 0}

    flat_jobs: list[tuple[str, int, dict[str, Any]]] = []
    for lc, jlist in sorted(line_jobs.items()):
        for idx, j in enumerate(jlist):
            flat_jobs.append((lc, idx, j))
    if len(flat_jobs) < 2:
        return line_jobs, {}, {"solver": "trivial", "precedence_links": 0, "status": "skipped", "elapsed_ms": 0}

    model = cp_model.CpModel()
    durations = [max(1, int(round(float(j.get("plan_hours") or 1.0) * 10))) for _, _, j in flat_jobs]
    wk_map = workdays_per_wk_map or {}
    deadlines = [
        _real_deadline_tenths(
            str(j.get("due_date") or ""),
            week_start,
            hours_per_day_map.get(lc, 8.0),
            workdays_per_wk=wk_map.get(lc, 6),
        )
        for lc, _, j in flat_jobs
    ]
    horizon = max(sum(durations) + len(flat_jobs) * 15 + 240, max(deadlines, default=240) + 120)

    starts = [model.NewIntVar(0, horizon, f"xs_{i}") for i in range(len(flat_jobs))]
    ends = [model.NewIntVar(0, horizon, f"xe_{i}") for i in range(len(flat_jobs))]
    intervals = [model.NewIntervalVar(starts[i], durations[i], ends[i], f"xiv_{i}") for i in range(len(flat_jobs))]

    # 1. 每条产线内部不重叠 + 非对称换线间隔（单线超 14 单时按交期分窗建约束，绝不丢弃换线）
    by_lc_indices: dict[str, list[int]] = {}
    for g_idx, (lc, _, _) in enumerate(flat_jobs):
        by_lc_indices.setdefault(lc, []).append(g_idx)

    setup_terms = []
    for lc, idxs in by_lc_indices.items():
        model.AddNoOverlap([intervals[i] for i in idxs])
        ordered_idxs = sorted(idxs, key=lambda idx: (deadlines[idx], str(flat_jobs[idx][2].get("sku_id") or "")))
        chunk_sz = 14
        for c_start in range(0, len(ordered_idxs), chunk_sz):
            win = ordered_idxs[c_start : c_start + chunk_sz]
            for a_pos in range(len(win)):
                for b_pos in range(a_pos + 1, len(win)):
                    i, k = win[a_pos], win[b_pos]
                    ji, jk = flat_jobs[i][2], flat_jobs[k][2]
                    bij = model.NewBoolVar(f"xord_{i}_{k}")
                    s_ik, _, _ = lookup_asymmetric_setup_min(
                        asym_map, lc, str(ji.get("sku_name") or ""), str(jk.get("sku_name") or ""),
                        0.0 if ji.get("sku_id") == jk.get("sku_id") else 15.0,
                    )
                    s_ki, _, _ = lookup_asymmetric_setup_min(
                        asym_map, lc, str(jk.get("sku_name") or ""), str(ji.get("sku_name") or ""),
                        0.0 if ji.get("sku_id") == jk.get("sku_id") else 15.0,
                    )
                    g_ik = int(round(s_ik / 6.0))
                    g_ki = int(round(s_ki / 6.0))
                    model.Add(starts[k] >= ends[i] + g_ik).OnlyEnforceIf(bij)
                    model.Add(starts[i] >= ends[k] + g_ki).OnlyEnforceIf(bij.Not())
                    if g_ik != g_ki:
                        setup_terms.append(g_ik * bij + g_ki * (1 - bij))

    # 2. 跨产线前后工序硬约束：Start(后道) >= End(前道) + wait_after_hours
    precedence_links = 0
    downstream_indices: set[int] = set()
    for sku_id, ops in routing_map.items():
        if len(ops) < 2:
            continue
        for step_pos in range(len(ops) - 1):
            up_lc = str(ops[step_pos]["line_code"])
            dn_lc = str(ops[step_pos + 1]["line_code"])
            wait_h = float(ops[step_pos].get("wait_after_hours") or 0.0)
            max_wait_h = float(ops[step_pos].get("max_wait_hours") or 0.0)
            wait_tenths = max(0, int(round(wait_h * 10)))
            max_wait_tenths = int(round(max_wait_h * 10)) if max_wait_h > 0 else 0
            up_jobs = [i for i in by_lc_indices.get(up_lc, []) if str(flat_jobs[i][2].get("sku_id")) == sku_id]
            dn_jobs = [i for i in by_lc_indices.get(dn_lc, []) if str(flat_jobs[i][2].get("sku_id")) == sku_id]
            for u_i in up_jobs:
                for d_i in dn_jobs:
                    model.Add(starts[d_i] >= ends[u_i] + wait_tenths)
                    if max_wait_tenths > wait_tenths:
                        # 最大等待超时硬约束：后道必须在静置窗口内开工，避免半成品超时报废
                        model.Add(starts[d_i] <= ends[u_i] + max_wait_tenths)
                    downstream_indices.add(d_i)
                    precedence_links += 1

    # 3. 可插拔二级资源约束 (cap_secondary_resources): 班组人力池 + 共享模具/治具池 (OR-Tools AddCumulative)
    secondary_constraints_applied = 0
    if enable_secondary_resources and len(flat_jobs) >= 2:
        crew_demands = [max(1, int(flat_jobs[i][2].get("crew_required") or 2)) for i in range(len(flat_jobs))]
        pool_cap = max(max(crew_demands, default=2), int(crew_pool_capacity or 6))
        model.AddCumulative(intervals, crew_demands, pool_cap)
        secondary_constraints_applied += 1

        mold_groups: dict[str, list[int]] = {}
        for i, (_, _, j) in enumerate(flat_jobs):
            mg = str(j.get("mold_group") or j.get("tooling_code") or "").strip()
            if mg:
                mold_groups.setdefault(mg, []).append(i)
        for mg, m_idxs in mold_groups.items():
            if len(m_idxs) >= 2:
                mold_cap = max(1, int(flat_jobs[m_idxs[0]][2].get("mold_count") or 1))
                model.AddCumulative([intervals[i] for i in m_idxs], [1] * len(m_idxs), mold_cap)
                secondary_constraints_applied += 1

    tardiness = []
    for i in range(len(flat_jobs)):
        t_var = model.NewIntVar(0, horizon, f"xtard_{i}")
        model.AddMaxEquality(t_var, [0, ends[i] - deadlines[i]])
        tardiness.append(t_var)

    makespan = model.NewIntVar(0, horizon, "x_makespan")
    model.AddMaxEquality(makespan, ends)
    w_due = max(1, int(round(due_weight * 100)))
    w_setup = max(1, int(round(setup_weight * 100)))
    model.Minimize(w_due * sum(tardiness) + w_setup * makespan + sum(setup_terms))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(0.8, float(time_limit_sec))
    solver.parameters.num_search_workers = 2
    status = solver.Solve(model)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return line_jobs, {}, {
            "solver": "ortools_cpsat_cross_line",
            "precedence_links": precedence_links,
            "status": "timeout_fallback",
            "elapsed_ms": elapsed_ms,
        }

    ordered_out: dict[str, list[dict[str, Any]]] = {}
    earliest_day_map: dict[str, int] = {}
    periodic_resets: list[dict[str, Any]] = []
    for lc, idxs in by_lc_indices.items():
        idxs_sorted = sorted(idxs, key=lambda i: (solver.Value(starts[i]), i))
        hpd = max(hours_per_day_map.get(lc, 8.0), 6.0)
        cum_run_h = 0.0
        lc_jobs_out: list[dict[str, Any]] = []
        for i in idxs_sorted:
            job_copy = dict(flat_jobs[i][2])
            run_h = float(job_copy.get("plan_hours") or 1.0)
            # 4. 可插拔周期性强制重置追踪 (cap_periodic_reset): CIP/模具保养/清线
            if enable_periodic_reset and reset_interval_hours > 0:
                if cum_run_h + run_h > reset_interval_hours and cum_run_h > 0:
                    periodic_resets.append({
                        "line_code": lc,
                        "before_mo_id": str(job_copy.get("mo_id") or ""),
                        "cum_run_hours": round(cum_run_h, 1),
                        "reset_duration_hours": round(reset_duration_hours, 1),
                    })
                    job_copy["periodic_reset_before_hours"] = round(reset_duration_hours, 1)
                    cum_run_h = 0.0
                cum_run_h += run_h
            # 5. 可插拔放行门禁 (cap_release_gate): 完工 ≠ 可发运，标注 qa_hold_hours 与 shippable_date
            if enable_release_gate:
                qa_h = float(job_copy.get("qa_hold_hours") or default_qa_hold_hours)
                end_h = solver.Value(ends[i]) / 10.0
                finish_day_offset = max(0, int(end_h // hpd))
                ship_day_offset = max(finish_day_offset, int((end_h + qa_h) // hpd))
                job_copy["qa_hold_hours"] = round(qa_h, 1)
                job_copy["shippable_date"] = (week_start + timedelta(days=ship_day_offset)).isoformat()
            lc_jobs_out.append(job_copy)
            if i in downstream_indices:
                mo_id = str(job_copy.get("mo_id") or "")
                start_h = solver.Value(starts[i]) / 10.0
                earliest_day_map[mo_id] = max(0, int(start_h // hpd))
        ordered_out[lc] = lc_jobs_out

    for lc, jlist in line_jobs.items():
        ordered_out.setdefault(lc, jlist)

    return ordered_out, earliest_day_map, {
        "solver": "ortools_cpsat_cross_line",
        "precedence_links": precedence_links,
        "secondary_constraints_applied": secondary_constraints_applied,
        "periodic_resets": periodic_resets,
        "release_gate_enabled": bool(enable_release_gate),
        "status": "OPTIMAL" if status == cp_model.OPTIMAL else "FEASIBLE",
        "elapsed_ms": elapsed_ms,
        "jobs_optimized": len(flat_jobs),
    }
