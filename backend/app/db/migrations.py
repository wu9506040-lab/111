"""增量数据库迁移引擎：基于列探测幂等执行 ALTER TABLE ADD COLUMN，保障老客户数据库平滑升级。"""

from __future__ import annotations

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

    if get_dialect(conn) == "sqlite":
        conn.execute("PRAGMA user_version = 4")
    return applied
