"""数据中台完备度体检、三条数据线同步状态与品名规格单位自动提取。"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any


ERP_CONNECTOR_SPECS: list[dict[str, Any]] = [
    {
        "connector": "SAP / 用友 / 金蝶 ERP Webhook",
        "endpoint": "POST /api/v1/ingestion/preview (multipart/form-data 或 JSON)",
        "tables": ["sales_history", "skus", "finished_goods_inventory", "warehouse_sku_stock", "material_inventory", "bom_items"],
        "auth": "API Token + 表头指纹配方自动放行",
        "status": "规范已就绪（本地上传即跑同款 Harness）",
    },
    {
        "connector": "MES 车间报工与工单同步",
        "endpoint": "POST /api/v1/ingestion/commit",
        "tables": ["work_orders", "work_order_reports"],
        "auth": "局域网内网直连 / 定时增量推送",
        "status": "规范已就绪",
    },
]


def get_data_readiness(conn: sqlite3.Connection) -> dict[str, Any]:
    """数据中台完备度体检：评估 6 大业务表是否就绪、已解锁哪些模块与缺失项的接入指引。"""
    checks = [
        ("skus", "SKU 主数据", "SELECT COUNT(*) c FROM skus", 1, "预测/画像/排产公共底座"),
        ("sales_history", "历史销量明细", "SELECT COUNT(*) c FROM sales_history WHERE is_duplicate='否'", 12, "需求预测、因子筛选与回测 WAPE"),
        ("line_weekly_calendar", "产线与周产能日历", "SELECT COUNT(*) c FROM line_weekly_calendar", 4, "S&OP 产销平衡与瓶颈识别"),
        ("finished_goods_inventory", "成品库存快照", "SELECT COUNT(*) c FROM finished_goods_inventory", 1, "库存覆盖天数与 MPS 净需求补产"),
        ("bom_items", "BOM 与物料库存", "SELECT COUNT(*) c FROM bom_items", 1, "BOM 展开、齐套校验与 KB-010 拦截"),
        ("work_orders", "生产工单", "SELECT COUNT(*) c FROM work_orders", 1, "APS 有限产能甘特图排产与急单插单"),
    ]
    items: list[dict[str, Any]] = []
    ready_cnt = 0
    missing_hints: list[str] = []
    for table_key, label, sql, min_rows, unlocks in checks:
        cnt = int(conn.execute(sql).fetchone()["c"])
        if cnt >= min_rows:
            status = "就绪"
            ready_cnt += 1
        elif cnt > 0:
            status = "偏少"
            missing_hints.append(f"建议补充「{label}」（当前 {cnt} 条，建议 ≥{min_rows} 条）以提升 {unlocks} 精度")
        else:
            status = "缺失"
            missing_hints.append(f"缺少「{label}」，上传后即可解锁：{unlocks}")
        items.append({
            "table_key": table_key,
            "label": label,
            "row_count": cnt,
            "min_recommended": min_rows,
            "status": status,
            "unlocks": unlocks,
        })

    # 额外检查是否存在“有销量但无产线日历”的孤儿 SKU
    orphan_skus = int(
        conn.execute(
            "SELECT COUNT(*) c FROM skus s WHERE s.status != '停产' AND NOT EXISTS (SELECT 1 FROM production_lines l WHERE l.line_code = s.main_line)"
        ).fetchone()["c"]
    )
    if orphan_skus > 0:
        missing_hints.append(f"检测到 {orphan_skus} 个在售 SKU 绑定的主产线不存在于产线主数据，请核对产线映射")

    score_pct = round((ready_cnt / len(checks)) * 100.0, 0)
    return {
        "score_pct": score_pct,
        "ready_count": ready_cnt,
        "total_domains": len(checks),
        "orphan_skus": orphan_skus,
        "items": items,
        "advice": missing_hints[0] if missing_hints else "六大中台数据域已全部就绪，可运行全链路预测、S&OP、MPS 与 APS 排产。",
        "missing_hints": missing_hints,
    }


def list_recipes_and_jobs(conn: sqlite3.Connection) -> dict[str, Any]:
    recipes = [dict(r) for r in conn.execute("SELECT * FROM ingestion_recipes ORDER BY updated_at DESC LIMIT 30").fetchall()]
    for r in recipes:
        r["mapping"] = json.loads(str(r.pop("mapping_json", "{}")))
    jobs = [
        dict(r)
        for r in conn.execute(
            "SELECT job_id, filename, sheet_name, detected_table, confidence, granularity, status, recipe_id, ai_mode, created_at, committed_at "
            "FROM ingestion_jobs ORDER BY created_at DESC LIMIT 20"
        ).fetchall()
    ]
    return {
        "recipes": recipes,
        "jobs": jobs,
        "connector_specs": ERP_CONNECTOR_SPECS,
        "readiness": get_data_readiness(conn),
        "lines": _data_freshness_lines(conn),
    }


def _data_freshness_lines(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """三条数据线的真实同步状态：上次同步时间、状态徽章与记录数（全部读库，不写死文案）。"""
    lines: list[dict[str, Any]] = []

    def _last_job(tables: tuple[str, ...]) -> dict[str, Any] | None:
        try:
            placeholders = ",".join("?" for _ in tables)
            row = conn.execute(
                f"""
                SELECT job_id, filename, status, created_at, committed_at
                FROM ingestion_jobs
                WHERE detected_table IN ({placeholders})
                ORDER BY COALESCE(NULLIF(committed_at, ''), created_at) DESC
                LIMIT 1
                """,
                tables,
            ).fetchone()
            return dict(row) if row else None
        except Exception:
            return None

    # 1) WMS 库存：成品 + 原料快照条数与最近一次库存类接入任务
    try:
        fg_cnt = int(conn.execute("SELECT COUNT(*) c FROM finished_goods_inventory").fetchone()["c"])
        mat_cnt = int(conn.execute("SELECT COUNT(*) c FROM material_inventory").fetchone()["c"])
    except Exception:
        fg_cnt = mat_cnt = 0
    inv_job = _last_job(("finished_goods_inventory", "material_inventory"))
    inv_sync = str((inv_job or {}).get("committed_at") or (inv_job or {}).get("created_at") or "")
    lines.append(
        {
            "key": "wms_inventory",
            "label": "WMS 成品 / 原料库存",
            "status": "就绪" if fg_cnt > 0 and mat_cnt > 0 else "待补数",
            "last_sync": inv_sync,
            "records": fg_cnt + mat_cnt,
            "unit": "条快照",
            "source": f"成品 {fg_cnt} · 原料 {mat_cnt}",
            "note": "库存只读，排产与齐套均基于该快照计算",
        }
    )

    # 2) ERP 订单：历史销量明细条数与销量类接入任务
    try:
        sales_cnt = int(conn.execute("SELECT COUNT(*) c FROM sales_history WHERE is_duplicate = '否'").fetchone()["c"])
    except Exception:
        sales_cnt = 0
    sales_job = _last_job(("sales_history",))
    lines.append(
        {
            "key": "erp_orders",
            "label": "ERP 销售订单与交期",
            "status": "就绪" if sales_cnt > 0 else "待补数",
            "last_sync": str((sales_job or {}).get("committed_at") or (sales_job or {}).get("created_at") or ""),
            "records": sales_cnt,
            "unit": "条销量周",
            "source": str((sales_job or {}).get("filename") or "初始快照"),
            "note": "新订单只进待评审池，不自动改已发布排程",
        }
    )

    # 3) 需求预测：当前执行版本的发布时间与预测行数
    ent = conn.execute("SELECT active_version FROM enterprise_config WHERE id = 1").fetchone()
    active_ver = str(ent["active_version"] or "") if ent else ""
    fv = None
    if active_ver:
        try:
            fv = conn.execute(
                "SELECT version, published_at, event_count FROM forecast_versions WHERE version = ?",
                (active_ver,),
            ).fetchone()
        except Exception:
            fv = None
    fc_cnt = 0
    if active_ver:
        try:
            fc_cnt = int(
                conn.execute("SELECT COUNT(*) c FROM forecast_baseline WHERE version = ?", (active_ver,)).fetchone()["c"]
            )
        except Exception:
            fc_cnt = 0
    lines.append(
        {
            "key": "demand_forecast",
            "label": "需求预测版本",
            "status": "就绪" if fc_cnt > 0 else "待补数",
            "last_sync": str((fv["published_at"] if fv else "") or ""),
            "records": fc_cnt,
            "unit": "条周预测",
            "source": f"版本 {active_ver or '—'} · 已采纳事件 {int((fv['event_count'] if fv else 0) or 0)} 条",
            "note": "每周定时重算，也可在下方立即重算一版",
        }
    )
    return lines


def extract_uom_from_product_name(name: str, base_uom: str = "箱") -> dict[str, Any] | None:
    """从单条品名规格（如 `245ml×24瓶/箱`、`12PCS/套`）提取单位换算建议。"""
    res = suggest_unit_conversions_from_names([{"sku_name": name}], base_uom=base_uom)
    return res[0] if res else None


def suggest_unit_conversions_from_names(
    rows: list[dict[str, Any]],
    *,
    base_uom: str = "箱",
) -> list[dict[str, Any]]:
    """从品名规格（如 `245ml×24瓶/箱`、`12PCS/套`）自动提取单位换算建议，零硬编码。"""
    pattern = re.compile(r"(\d+(?:\.\d+)?)\s*(瓶|盒|袋|听|支|罐|件|个|包|PCS|pcs|片|套)\s*/\s*(箱|套|托|打|组|盒|提|包|板)")
    seen: set[tuple[str, str]] = set()
    suggestions: list[dict[str, Any]] = []
    for r in rows:
        name = str(r.get("sku_name") or r.get("品名规格") or r.get("存货名称") or r.get("商品名称") or "")
        sku_id = str(r.get("sku_id") or r.get("存货编码") or r.get("料号") or "*").strip() or "*"
        for m in pattern.finditer(name):
            qty = float(m.group(1))
            sub_u = m.group(2)
            pack_u = m.group(3)
            if qty <= 0:
                continue
            if pack_u == base_uom:
                key = (sku_id, sub_u)
                if key not in seen:
                    seen.add(key)
                    suggestions.append({
                        "sku_id": sku_id,
                        "unit_name": sub_u,
                        "factor_to_base": round(1.0 / qty, 6),
                        "pack_factor": qty,
                        "notes": f"1{pack_u}={qty:g}{sub_u}",
                    })
            elif sub_u == base_uom:
                key = (sku_id, pack_u)
                if key not in seen:
                    seen.add(key)
                    suggestions.append({
                        "sku_id": sku_id,
                        "unit_name": pack_u,
                        "factor_to_base": qty,
                        "pack_factor": qty,
                        "notes": f"1{pack_u}={qty:g}{sub_u}",
                    })
    return suggestions
