"""增量数据库迁移引擎：基于列探测幂等执行 ALTER TABLE ADD COLUMN，保障老客户数据库平滑升级。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

MIGRATIONS: list[tuple[str, str, str]] = [
    # (table_name, column_name, column_def)
    ("sales_history", "uncensored_qty", "REAL"),
    ("sales_history", "clean_batch_id", "TEXT NOT NULL DEFAULT ''"),
    ("ai_clarifications", "action_map_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("auto_plan_schedule", "lock_token", "TEXT NOT NULL DEFAULT ''"),
    ("auto_plan_schedule", "locked_until", "TEXT NOT NULL DEFAULT ''"),
    ("material_inventory", "moq", "REAL NOT NULL DEFAULT 100.0"),
    ("bom_items", "parent_code", "TEXT NOT NULL DEFAULT ''"),
    ("bom_items", "child_type", "TEXT NOT NULL DEFAULT '原料'"),
    ("sales_history", "unit_price", "REAL"),
    ("sales_history", "discount_rate", "REAL NOT NULL DEFAULT 1.0"),
    ("sales_history", "channel_sellout_qty", "REAL"),
    # Wave 2: Agent Harness 可观测性字段
    ("agent_runs", "actor_role", "TEXT NOT NULL DEFAULT ''"),
    ("agent_runs", "tokens_in", "INTEGER NOT NULL DEFAULT 0"),
    ("agent_runs", "tokens_out", "INTEGER NOT NULL DEFAULT 0"),
    ("agent_runs", "fallback_reason", "TEXT NOT NULL DEFAULT ''"),
    ("agent_runs", "verifier_notes", "TEXT NOT NULL DEFAULT ''"),
    # Four Pillars: 知识库规则优先级、有效期与结构化补丁
    ("knowledge_rules", "priority", "INTEGER NOT NULL DEFAULT 50"),
    ("knowledge_rules", "effective_from", "TEXT NOT NULL DEFAULT ''"),
    ("knowledge_rules", "effective_to", "TEXT NOT NULL DEFAULT ''"),
    ("knowledge_rules", "structured_patch_json", "TEXT NOT NULL DEFAULT '{}'"),
    # Batch C: BOM 工艺损耗率
    ("bom_items", "scrap_rate", "REAL NOT NULL DEFAULT 0.0"),
    # Refactor V2: 库存保质期与版本归档元数据
    ("finished_goods_inventory", "min_shelf_life_days", "INTEGER NOT NULL DEFAULT 90"),
    ("material_inventory", "min_shelf_life_days", "INTEGER NOT NULL DEFAULT 90"),
    ("operation_snapshots", "version_name", "TEXT NOT NULL DEFAULT ''"),
    ("operation_snapshots", "module_type", "TEXT NOT NULL DEFAULT 'aps'"),
    ("operation_snapshots", "note", "TEXT NOT NULL DEFAULT ''"),
    # V3.0 阶段二/三：商品经营经济学与物流托盘字段（单价 / 单位成本 / 毛利率 / 箱规 / 整托装箱数）
    ("skus", "unit_price", "REAL NOT NULL DEFAULT 0"),
    ("skus", "unit_cost", "REAL NOT NULL DEFAULT 0"),
    ("skus", "carton_qty", "INTEGER NOT NULL DEFAULT 24"),
    ("skus", "gross_margin", "REAL NOT NULL DEFAULT 0.38"),
    ("skus", "pallet_qty", "INTEGER NOT NULL DEFAULT 50"),
    # V3.1 产销全闭环：工单拖拽指定排程起始日
    ("work_orders", "pinned_start_date", "TEXT NOT NULL DEFAULT ''"),
]

INDEX_STATEMENTS: list[str] = [
    "CREATE INDEX IF NOT EXISTS idx_sales_sku_wk_dup ON sales_history(sku_id, week_start, is_duplicate)",
    "CREATE INDEX IF NOT EXISTS idx_fb_ver_sku_wk ON forecast_baseline(version, sku_id, week_start)",
    "CREATE INDEX IF NOT EXISTS idx_wo_line_due ON work_orders(line_code, due_date)",
    "CREATE INDEX IF NOT EXISTS idx_ewi_status_sku_wk ON event_weekly_impacts(status, sku_id, week_start)",
]


def _table_columns(conn: Any, table_name: str) -> set[str]:
    from backend.app.db.adapter import get_dialect

    if get_dialect(conn) == "postgresql":
        rows = conn.execute(
            "SELECT column_name AS name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?",
            (table_name,),
        ).fetchall()
    else:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(r["name"]) for r in rows}


def run_migrations(conn: sqlite3.Connection) -> list[str]:
    """安全幂等地为已存在表补充新列，并设置默认自治阈值校准与内置本地角色账号。"""
    applied: list[str] = []
    for tbl, col, col_def in MIGRATIONS:
        cols = _table_columns(conn, tbl)
        if not cols or col in cols:
            continue
        conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col} {col_def}")
        applied.append(f"{tbl}.{col}")

    # 初始化本地演示/单企业角色切换账号（无外部依赖，直接复用 owner_role 体系）
    default_users = [
        ("U-ADMIN", "admin", "张厂长（全局管理）", "管理层"),
        ("U-DATA", "data_mgr", "李敏（数据治理）", "数据管理员"),
        ("U-PLAN", "planner", "陈雪（需求计划员）", "需求计划员"),
        ("U-SCHED", "scheduler", "王磊（排程主管）", "排程主管"),
    ]
    for uid, uname, dname, role in default_users:
        if not conn.execute("SELECT 1 FROM local_users WHERE user_id = ?", (uid,)).fetchone():
            conn.execute(
                "INSERT INTO local_users (user_id, username, display_name, role, password_hash, is_active, created_at) VALUES (?,?,?,?,'local-auth',1,'2026-12-09')",
                (uid, uname, dname, role),
            )
    # 初始化可配置的加班与成本核算参数（可由配置页或企业知识库规则文档自动覆盖，消除 S&OP/APS 硬编码冲突）
    default_constraints = [
        ("允许周末加班", "软约束", 1.0, "开关", "控制 APS 在开启加班时是否允许非工作日排产（1=允许，0=禁止）", 1, 1, "支持由企业制度文档自动覆写"),
        ("周末加班工时上限", "软约束", 4.0, "小时/日", "非工作日（周末/休息日）单日最大加班上限，防止按整班白送产能", 1, 1, "支持按企业制度配置与文档提取"),
        ("加班综合费率", "成本参数", 1240.0, "元/小时", "S&OP 与 APS 统一口径的加班小时综合成本（人工+能耗）", 1, 1, "消除 S&OP 与 APS 费率不一致"),
        ("外协单件成本", "成本参数", 40.0, "元/件", "S&OP 外协扩能场景的单件委外加工成本基准", 1, 1, "可按企业实际合同价配置"),
        ("延交沟通折扣成本", "成本参数", 7.5, "元/件", "S&OP 需求延交场景的单件客户补偿/折扣估算基准", 1, 1, "可按企业客户协议配置"),
        ("夜班日增工时", "成本参数", 4.0, "小时/日", "单条产线增开夜班时每日净增可用工时基准", 1, 1, "推演与扩能统一口径"),
        ("夜班周增成本", "成本参数", 8500.0, "元/周", "单条产线增开夜班的每周班组增量成本基准", 1, 1, "推演与扩能统一口径"),
    ]
    for item_name, itype, val_num, unit, desc, editable, enabled, note in default_constraints:
        if not conn.execute("SELECT 1 FROM aps_constraints WHERE item_name = ?", (item_name,)).fetchone():
            conn.execute(
                """
                INSERT INTO aps_constraints
                (item_name, item_type, value_num, unit, description, is_editable, is_enabled, impact_note)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (item_name, itype, val_num, unit, desc, editable, enabled, note),
            )

    # 初始化统一异常提醒规则表与消息通知状态表（兼容 SQLite 与 PostgreSQL）
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_rules (
            id INTEGER PRIMARY KEY,
            load_warn_pct REAL NOT NULL DEFAULT 95.0,
            inventory_min_days REAL NOT NULL DEFAULT 7.0,
            forecast_drift_pct REAL NOT NULL DEFAULT 15.0,
            notify_material_shortage INTEGER NOT NULL DEFAULT 1,
            notify_data_anomaly INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    if not conn.execute("SELECT 1 FROM alert_rules WHERE id = 1").fetchone():
        conn.execute(
            """
            INSERT INTO alert_rules
            (id, load_warn_pct, inventory_min_days, forecast_drift_pct, notify_material_shortage, notify_data_anomaly, updated_at)
            VALUES (1, 95.0, 7.0, 15.0, 1, 1, '')
            """
        )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notification_states (
            notif_key TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'unread',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    for idx_sql in INDEX_STATEMENTS:
        from backend.app.db.adapter import safe_execute_optional

        safe_execute_optional(conn, idx_sql)
    from backend.app.db.adapter import get_dialect

    _sanitize_legacy_dirty_records(conn)
    _backfill_inventory_shelf_life(conn)
    _backfill_demo_aps_samples(conn)
    _ensure_v3_phase3_schema(conn)
    try:
        from backend.app.services import consensus

        consensus.ensure_commercial_seed(conn)
    except Exception:
        pass

    if get_dialect(conn) == "sqlite":
        conn.execute("PRAGMA user_version = 5")
    return applied


def _ensure_v3_phase3_schema(conn: Any) -> None:
    """幂等建表并补齐 V3.0 阶段三业财、多仓、运费矩阵与替代料持久化表结构。"""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS warehouses (
            warehouse_code TEXT PRIMARY KEY,
            warehouse_name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'RDC',
            region TEXT NOT NULL DEFAULT '',
            capacity_cases REAL NOT NULL DEFAULT 10000,
            freight_per_truck REAL NOT NULL DEFAULT 10000,
            cases_per_truck REAL NOT NULL DEFAULT 1500,
            is_active INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS warehouse_inventory (
            warehouse_code TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            on_hand REAL NOT NULL DEFAULT 0,
            in_transit REAL NOT NULL DEFAULT 0,
            safety_stock REAL NOT NULL DEFAULT 0,
            avg_wk_demand REAL NOT NULL DEFAULT 0,
            min_shelf_life_days INTEGER NOT NULL DEFAULT 90,
            total_shelf_life_days INTEGER NOT NULL DEFAULT 180,
            PRIMARY KEY (warehouse_code, sku_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS freight_matrix (
            from_warehouse_code TEXT NOT NULL,
            to_warehouse_code TEXT NOT NULL,
            freight_per_truck REAL NOT NULL DEFAULT 10500,
            cases_per_truck REAL NOT NULL DEFAULT 1500,
            lead_time_days INTEGER NOT NULL DEFAULT 2,
            unit_freight_yuan REAL NOT NULL DEFAULT 7.0,
            PRIMARY KEY (from_warehouse_code, to_warehouse_code)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS alternate_bom (
            material_id TEXT NOT NULL,
            alt_material_id TEXT NOT NULL,
            alt_material_name TEXT NOT NULL,
            supplier TEXT NOT NULL DEFAULT '',
            available_qty REAL NOT NULL DEFAULT 0,
            unit TEXT NOT NULL DEFAULT 'kg',
            conversion_ratio REAL NOT NULL DEFAULT 1.0,
            cost_delta_pct REAL NOT NULL DEFAULT 0.0,
            is_enabled INTEGER NOT NULL DEFAULT 0,
            approved_by TEXT NOT NULL DEFAULT '品控部',
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (material_id, alt_material_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sku_line_rates (
            sku_id TEXT NOT NULL,
            line_code TEXT NOT NULL,
            net_rate REAL NOT NULL DEFAULT 60.0,
            eff_factor REAL NOT NULL DEFAULT 1.0,
            is_primary INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (sku_id, line_code)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS line_daily_calendar (
            line_code TEXT NOT NULL,
            plan_date TEXT NOT NULL,
            shift_mode TEXT NOT NULL DEFAULT 'standard',
            base_hours REAL NOT NULL DEFAULT 8.0,
            overtime_hours REAL NOT NULL DEFAULT 0.0,
            is_off INTEGER NOT NULL DEFAULT 0,
            overtime_cost_rate REAL NOT NULL DEFAULT 1240.0,
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (line_code, plan_date)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS shortage_allocations (
            sku_id TEXT NOT NULL,
            channel_name TEXT NOT NULL,
            priority_rank INTEGER NOT NULL DEFAULT 1,
            share_pct REAL NOT NULL DEFAULT 25.0,
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (sku_id, channel_name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sku_consensus_overrides (
            version TEXT NOT NULL,
            week_start TEXT NOT NULL,
            sku_id TEXT NOT NULL,
            override_qty REAL NOT NULL DEFAULT 0.0,
            note TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (version, week_start, sku_id)
        )
        """
    )

    # 幂等补齐运费矩阵种子（华南东莞总仓 / 华东嘉兴中转仓 / 华北天津分仓）
    fm_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM freight_matrix").fetchone()["c"])
    if fm_cnt == 0:
        routes = [
            ("WH-DG", "WH-JX", 10500.0, 1500.0, 2, 7.0),
            ("WH-JX", "WH-DG", 10500.0, 1500.0, 2, 7.0),
            ("WH-DG", "WH-TJ", 13800.0, 1500.0, 3, 9.2),
            ("WH-TJ", "WH-DG", 13800.0, 1500.0, 3, 9.2),
            ("WH-JX", "WH-TJ", 8800.0, 1500.0, 2, 5.87),
            ("WH-TJ", "WH-JX", 8800.0, 1500.0, 2, 5.87),
        ]
        for r in routes:
            conn.execute(
                """
                INSERT OR IGNORE INTO freight_matrix
                (from_warehouse_code, to_warehouse_code, freight_per_truck, cases_per_truck, lead_time_days, unit_freight_yuan)
                VALUES (?,?,?,?,?,?)
                """,
                r,
            )

    # 幂等回填 SKU 毛利率与托盘装箱系数
    sku_cols = _table_columns(conn, "skus")
    if {"unit_price", "unit_cost", "gross_margin", "pallet_qty"}.issubset(sku_cols):
        conn.execute(
            """
            UPDATE skus
            SET gross_margin = ROUND((unit_price - unit_cost) / unit_price, 4)
            WHERE unit_price > 0 AND unit_cost > 0 AND (gross_margin <= 0 OR ABS(gross_margin - 0.38) < 1e-6)
            """
        )
        conn.execute(
            """
            UPDATE skus
            SET pallet_qty = CASE WHEN category LIKE '%礼盒%' THEN 40 ELSE 50 END
            WHERE pallet_qty IS NULL OR pallet_qty <= 0
            """
        )


def _backfill_demo_aps_samples(conn: Any) -> None:
    """幂等补齐演示所需的多工序静置与第二张 Day 1 冻结工单，不改动库存缺口 / 排程冲突 / OTD 口径。"""
    from backend.app.services.aps_cpsat import DEFAULT_ROUTING_OPS, ensure_routing_and_matrix_seeded

    try:
        ensure_routing_and_matrix_seeded(conn)
    except Exception:
        return

    # 1) 把新增的多工序路线回填到已生效排程的 item_json，保证 /aps/overview 正式计划可直接展示白盒依据
    for sku_id in ("SKU-1001", "SKU-1007"):
        ops = sorted(
            [op for op in DEFAULT_ROUTING_OPS if op[0] == sku_id],
            key=lambda op: op[1],
        )
        if len(ops) < 2:
            continue
        pre, post = ops[0], ops[-1]
        note = f"前道 {pre[3]}({pre[2]}) + 静置 {pre[5]}h → 后道 {post[3]}({post[2]})"
        try:
            rows = conn.execute(
                "SELECT mo_id, item_json FROM active_aps_schedule WHERE sku_id = ?",
                (sku_id,),
            ).fetchall()
        except Exception:
            rows = []
        for row in rows:
            try:
                item = json.loads(str(row["item_json"] or "{}"))
            except (TypeError, ValueError):
                item = {}
            if not isinstance(item, dict) or item.get("multi_stage_note"):
                continue
            item["multi_stage_note"] = note
            conn.execute(
                "UPDATE active_aps_schedule SET item_json = ? WHERE mo_id = ?",
                (json.dumps(item, ensure_ascii=False), str(row["mo_id"])),
            )

    # 2) 第二张冻结工单：Day 1 L2 首单 MO-2612-007。使用标记位保证只播种一次，后续人工解冻不会被重复覆盖。
    marker = "demo_seed:second_day1_frozen"
    if conn.execute("SELECT 1 FROM system_kv WHERE k = ?", (marker,)).fetchone():
        return
    wo = conn.execute(
        "SELECT is_frozen, freeze_note FROM work_orders WHERE mo_id = 'MO-2612-007'"
    ).fetchone()
    if not wo:
        return
    if int(wo["is_frozen"] or 0) == 0:
        freeze_note = "已开工，冻结期内不重排（Day 1 L2 首单）"
        conn.execute(
            "UPDATE work_orders SET is_frozen = 1, freeze_note = ? WHERE mo_id = 'MO-2612-007'",
            (freeze_note,),
        )
        active = conn.execute(
            "SELECT item_json FROM active_aps_schedule WHERE mo_id = 'MO-2612-007'"
        ).fetchone()
        if active:
            try:
                item = json.loads(str(active["item_json"] or "{}"))
            except (TypeError, ValueError):
                item = {}
            if isinstance(item, dict):
                item["is_frozen"] = 1
                item["freeze_note"] = freeze_note
                conn.execute(
                    "UPDATE active_aps_schedule SET is_frozen = 1, item_json = ? WHERE mo_id = 'MO-2612-007'",
                    (json.dumps(item, ensure_ascii=False),),
                )
    conn.execute(
        "INSERT INTO system_kv (k, val, updated_at) VALUES (?, '1', ?)",
        (marker, "2026-12-14"),
    )


def _backfill_inventory_shelf_life(conn: Any) -> None:
    """把成品/原料默认 90 天的保质期补齐为真实差异化天数（幂等，仅覆盖仍为默认值的行）。"""
    from backend.app.services.shelf_life import material_min_shelf_life, sku_min_shelf_life

    try:
        fg_rows = conn.execute(
            """
            SELECT f.sku_id, COALESCE(s.category, '') AS category, f.min_shelf_life_days
            FROM finished_goods_inventory f
            LEFT JOIN skus s ON s.sku_id = f.sku_id
            """
        ).fetchall()
    except Exception:
        fg_rows = []
    for r in fg_rows:
        cur = int(r["min_shelf_life_days"] or 0)
        if cur not in (0, 90):
            continue
        val = sku_min_shelf_life(str(r["sku_id"]), str(r["category"] or ""))
        if val != cur:
            conn.execute(
                "UPDATE finished_goods_inventory SET min_shelf_life_days = ? WHERE sku_id = ?",
                (val, str(r["sku_id"])),
            )

    try:
        mat_rows = conn.execute(
            "SELECT material_id, material_type, min_shelf_life_days FROM material_inventory"
        ).fetchall()
    except Exception:
        mat_rows = []
    for r in mat_rows:
        cur = int(r["min_shelf_life_days"] or 0)
        if cur not in (0, 90):
            continue
        val = material_min_shelf_life(str(r["material_id"]), str(r["material_type"] or ""))
        if val != cur:
            conn.execute(
                "UPDATE material_inventory SET min_shelf_life_days = ? WHERE material_id = ?",
                (val, str(r["material_id"])),
            )


def _sanitize_legacy_dirty_records(conn: Any) -> None:
    """幂等清洗存量数据库中的截断标题、重复规则与工程黑话，保证前台展示始终干净专业。"""
    import re

    # 读取动态产线中文名映射（L4 -> 礼盒线）
    line_map: dict[str, str] = {}
    try:
        for row in conn.execute("SELECT line_code, line_name FROM production_lines").fetchall():
            lc = str(row["line_code"] or "").strip().upper()
            ln = re.sub(r"^L\d+\s*", "", str(row["line_name"] or "").strip(), flags=re.IGNORECASE).strip()
            if lc and ln:
                line_map[lc] = ln
    except Exception:
        line_map = {}

    def _clean_text(txt: str) -> str:
        out = txt or ""
        for lc, ln in line_map.items():
            out = re.sub(rf"(?<![A-Za-z0-9]){re.escape(lc)}(?![A-Za-z0-9])\s*(?:{re.escape(ln)})?", ln, out)
        out = re.sub(r"^(?:AI\s*建议[：:]\s*)+", "", out.strip())
        return out

    # 1. 修复截断/重复/带编号的 knowledge_rules
    exact_rule_fixes: dict[str, tuple[str, str]] = {
        "KB-015": (
            f"{line_map.get('L4', '礼盒线')}禁止加班，敏感品项排在班次最后并做 60 分钟深层清洗",
            f"{line_map.get('L4', '礼盒线')}不安排加班；含花生、坚果与乳制品工单排在班次最后并执行 60 分钟深层清洗隔离",
        ),
        "KB-023": (
            "启用多模型融合预测（3 折滚动回测自动择优）",
            "自动融合多类预测模型，按历史回测准确度动态加权输出",
        ),
        "KB-024": (
            "拉宽旺季备货安全上限系数至 1.50（防断货导向）",
            "旺季期间适度放宽安全备货上限，降低热销品缺货风险",
        ),
        "KB-025": (
            "敏感品项排在班次最后并预留 45 分钟深层清洗隔离",
            "含过敏原或乳制品工单自动排在班次最后，并预留 45 分钟深层清洗时间",
        ),
    }
    try:
        for rid, (new_desc, new_act) in exact_rule_fixes.items():
            row = conn.execute("SELECT description, action FROM knowledge_rules WHERE rule_id = ?", (rid,)).fetchone()
            if not row:
                continue
            cur_d = str(row["description"] or "")
            if any(bad in cur_d for bad in ("L4", "Global-LGBM", "P90", "CIP", "（3 ", "时长 4")):
                conn.execute(
                    "UPDATE knowledge_rules SET description = ?, action = ? WHERE rule_id = ?",
                    (new_desc, new_act, rid),
                )
        # 去重：KB-026 若与 KB-025 均为 45 分钟清洗隔离规则，自动归档为已合并避免重复展示
        r25 = conn.execute("SELECT status FROM knowledge_rules WHERE rule_id = 'KB-025'").fetchone()
        r26 = conn.execute("SELECT description, status FROM knowledge_rules WHERE rule_id = 'KB-026'").fetchone()
        if r25 and r26 and str(r26["status"]) == "生效" and "45" in str(r26["description"] or "") and ("CIP" in str(r26["description"] or "") or "清洗" in str(r26["description"] or "")):
            conn.execute(
                "UPDATE knowledge_rules SET status = '已合并', notes = '与 KB-025 清洗隔离规则同义，系统已自动去重合并' WHERE rule_id = 'KB-026'"
            )
    except Exception:
        pass

    # 2. 清洗 review_todos 中的工程黑话、重复前缀与产线代号
    try:
        rows = conn.execute("SELECT todo_id, title, ai_advice FROM review_todos").fetchall()
        for r in rows:
            tid = str(r["todo_id"])
            t0 = str(r["title"] or "")
            a0 = str(r["ai_advice"] or "")
            t1 = _clean_text(t0)
            a1 = _clean_text(a0)
            for old, new in (
                ("POS 重复回传", "销售单据重复回传"),
                ("TFT 训练超时降级", "复杂预测模型超时已自动兜底"),
                ("沿用上版 LightGBM 结果", "已自动沿用稳定基线模型结果"),
                ("超 3σ", "超出异常尖峰阈值"),
                ("3σ", "异常尖峰阈值"),
            ):
                t1 = t1.replace(old, new)
                a1 = a1.replace(old, new)
            if t1 != t0 or a1 != a0:
                conn.execute(
                    "UPDATE review_todos SET title = ?, ai_advice = ? WHERE todo_id = ?",
                    (t1, a1, tid),
                )
    except Exception:
        pass
