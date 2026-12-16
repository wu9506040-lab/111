"""AI 异构数据接入 Harness：自动识别杂乱企业表格类型、语义映射字段、日度转周度、置信度例外审核与配方沉淀。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

import openpyxl

from backend.app.agent import ledger, llm_client
from backend.app.db.connection import append_audit, now_iso
from backend.app.services import cleaning, profiles

# ============================================================================
# 统一数据中台目标表规范（Canonical Target Schemas）
# ============================================================================

CANONICAL_TABLES: dict[str, dict[str, Any]] = {
    "sales_history": {
        "label": "历史销量明细 (sales_history)",
        "required": ["sku_id", "week_start", "actual_qty"],
        "optional": ["channel", "sku_name", "stockout_days", "unit", "order_no"],
        "aliases": {
            "sku_id": ["sku_id", "sku", "sku编码", "商品编码", "货号", "品号", "物料编号", "产品编码", "item_code", "product_id"],
            "sku_name": ["sku_name", "商品名称", "品名", "产品名称", "商品", "item_name"],
            "week_start": ["week_start", "周起始日", "日期", "销售日期", "出库日期", "下单日期", "单据日期", "周次", "date", "order_date"],
            "actual_qty": ["actual_qty", "销量", "实绩", "实际销量", "出库量", "发货量", "销售数量", "数量", "qty", "quantity", "sales_qty"],
            "channel": ["channel", "渠道", "销售渠道", "平台", "大区", "门店渠道"],
            "stockout_days": ["stockout_days", "断货天数", "缺货天数", "无货天数"],
            "unit": ["unit", "单位", "计量单位"],
            "order_no": ["order_no", "单据号", "订单号", "流水号"],
        },
    },
    "skus": {
        "label": "SKU 主数据 (skus)",
        "required": ["sku_id", "sku_name"],
        "optional": ["category", "main_line", "factory_code", "main_channel", "unit", "status", "demand_class", "shelf_life_days"],
        "aliases": {
            "sku_id": ["sku_id", "sku", "sku编码", "商品编码", "货号", "品号", "产品编码"],
            "sku_name": ["sku_name", "商品名称", "品名", "产品名称", "名称"],
            "category": ["category", "品类", "产品品类", "大类", "类别"],
            "main_line": ["main_line", "主产线", "产线", "默认产线", "line_code"],
            "factory_code": ["factory_code", "工厂", "工厂编码", "所属工厂"],
            "main_channel": ["main_channel", "主渠道", "核心渠道", "渠道"],
            "unit": ["unit", "单位", "计量单位"],
            "status": ["status", "状态", "商品状态", "在售状态"],
            "demand_class": ["demand_class", "ABC", "XYZ", "需求分类", "分类"],
            "shelf_life_days": ["shelf_life_days", "保质期", "保质期天"],
        },
    },
    "finished_goods_inventory": {
        "label": "成品库存快照 (finished_goods_inventory)",
        "required": ["sku_id", "on_hand_qty"],
        "optional": ["sku_name", "safety_stock", "in_transit_qty", "warehouse"],
        "aliases": {
            "sku_id": ["sku_id", "sku", "sku编码", "商品编码", "货号", "品号"],
            "sku_name": ["sku_name", "商品名称", "品名"],
            "on_hand_qty": ["on_hand_qty", "在库库存", "现存量", "可用库存", "库存数量", "期末库存", "库存", "stock_qty"],
            "safety_stock": ["safety_stock", "安全库存", "最低库存"],
            "in_transit_qty": ["in_transit_qty", "在途库存", "在途量"],
            "warehouse": ["warehouse", "仓库", "库位"],
        },
    },
    "bom_items": {
        "label": "BOM 物料清单 (bom_items)",
        "required": ["sku_id", "material_id", "qty_per_unit"],
        "optional": ["material_name", "unit", "loss_rate"],
        "aliases": {
            "sku_id": ["sku_id", "成品编码", "父件编码", "商品编码", "sku"],
            "material_id": ["material_id", "物料编码", "子件编码", "原料编码", "料号"],
            "material_name": ["material_name", "物料名称", "子件名称", "原料名称"],
            "qty_per_unit": ["qty_per_unit", "单耗", "用量", "单位用量", "bom用量", "配比"],
            "unit": ["unit", "单位", "物料单位"],
            "loss_rate": ["loss_rate", "损耗率", "良率损耗"],
        },
    },
    "work_orders": {
        "label": "生产工单 (work_orders)",
        "required": ["mo_id", "sku_id", "plan_qty", "due_date"],
        "optional": ["line_code", "priority", "kitting_status", "sku_name"],
        "aliases": {
            "mo_id": ["mo_id", "工单号", "生产单号", "任务单号", "wo_no"],
            "sku_id": ["sku_id", "商品编码", "成品编码", "sku", "货号"],
            "sku_name": ["sku_name", "商品名称", "品名"],
            "plan_qty": ["plan_qty", "计划数量", "排产数量", "工单数量", "数量"],
            "due_date": ["due_date", "交期", "完工日期", "要求交期", "交付日期"],
            "line_code": ["line_code", "产线", "产线编码", "工作中心"],
            "priority": ["priority", "优先级", "紧急度"],
            "kitting_status": ["kitting_status", "齐套状态", "缺料状态"],
        },
    },
}

ERP_CONNECTOR_SPECS: list[dict[str, Any]] = [
    {
        "connector": "SAP / 用友 / 金蝶 ERP Webhook",
        "endpoint": "POST /api/v1/ingestion/preview (multipart/form-data 或 JSON)",
        "tables": ["sales_history", "skus", "finished_goods_inventory", "bom_items"],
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


def _header_fingerprint(headers: list[str]) -> str:
    norm = sorted(re.sub(r"\s+", "", h.strip().lower()) for h in headers if h.strip())
    return hashlib.sha256("|".join(norm).encode("utf-8")).hexdigest()[:16]


def _parse_date(val: Any) -> date | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if not s:
        return None
    s_clean = s.split(" ")[0].replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y-%m"):
        try:
            dt = datetime.strptime(s_clean, fmt).date()
            return dt
        except ValueError:
            continue
    return None


def _to_monday(d: date) -> str:
    return (d - timedelta(days=d.weekday())).isoformat()


def _parse_float(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "")
    if not s:
        return None
    m = re.match(r"^([+\-]?\d+(?:\.\d+)?)", s)
    return float(m.group(1)) if m else None


def _read_tabular_bytes(filename: str, content: bytes, sheet_name: str | None = None) -> tuple[list[str], list[dict[str, Any]], list[str], str]:
    lower = filename.lower()
    if lower.endswith(".csv"):
        text = None
        for enc in ("utf-8-sig", "gb18030", "gbk", "utf-8"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("无法识别 CSV 文件编码，请保存为 UTF-8 或 GBK 格式")
        reader = csv.DictReader(io.StringIO(text))
        headers = [str(h or "").strip() for h in (reader.fieldnames or []) if str(h or "").strip()]
        rows = [{str(k or "").strip(): v for k, v in row.items() if str(k or "").strip()} for row in reader]
        return headers, rows, ["CSV"], "CSV"

    if lower.endswith((".xlsx", ".xlsm")):
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
        sheets = list(wb.sheetnames)
        chosen = sheet_name if (sheet_name and sheet_name in sheets) else sheets[0]
        ws = wb[chosen]
        raw_rows = list(ws.iter_rows(values_only=True))
        # 自动跳过前置标题空行，定位真正表头行（至少 2 个非空单元格）
        header_idx = 0
        for idx, r in enumerate(raw_rows[:8]):
            non_empty = [c for c in r if c is not None and str(c).strip() != ""]
            if len(non_empty) >= 2:
                header_idx = idx
                break
        if not raw_rows:
            raise ValueError("工作表为空")
        headers = [str(c).strip() if c is not None else f"列{i+1}" for i, c in enumerate(raw_rows[header_idx])]
        rows = []
        for r in raw_rows[header_idx + 1 :]:
            if not any(c is not None and str(c).strip() != "" for c in r):
                continue
            rows.append({headers[i]: (r[i] if i < len(r) else None) for i in range(len(headers))})
        return headers, rows, sheets, chosen

    raise ValueError("目前仅支持 .csv / .xlsx 格式文件")


def _heuristic_match(headers: list[str], rows: list[dict[str, Any]]) -> dict[str, Any]:
    """确定性表类型识别与列名语义匹配（同时作为 LLM 基线与离线降级引擎）。"""
    best_table = "sales_history"
    best_score = -1.0
    best_cols: list[dict[str, Any]] = []

    for tbl_name, spec in CANONICAL_TABLES.items():
        aliases: dict[str, list[str]] = spec["aliases"]
        used_targets: set[str] = set()
        col_matches: list[dict[str, Any]] = []
        req_hits = 0
        opt_hits = 0

        for h in headers:
            h_norm = re.sub(r"[\s_\-()（）]+", "", h.lower())
            matched_target = ""
            conf = 0.0
            reason = "未匹配到标准字段"

            for target, alias_list in aliases.items():
                if target in used_targets:
                    continue
                for a in alias_list:
                    a_norm = re.sub(r"[\s_\-()（）]+", "", a.lower())
                    if h_norm == a_norm:
                        matched_target = target
                        conf = 0.96
                        reason = f"表头「{h}」与标准字段 {target} 精确匹配"
                        break
                    if a_norm in h_norm or h_norm in a_norm:
                        if 0.84 > conf:
                            matched_target = target
                            conf = 0.86 if len(a_norm) >= 2 else 0.72
                            reason = f"表头「{h}」包含关键词「{a}」，推断映射为 {target}"
                if conf >= 0.95:
                    break

            # 基于样本值做兜底推断（如列值形如 SKU-1002 或 2026-12-01）
            if not matched_target and rows:
                samples = [str(r.get(h, "") or "").strip() for r in rows[:10] if r.get(h) not in (None, "")]
                if samples:
                    if all(re.match(r"^SKU[-_]?\d+", s, re.I) for s in samples[:5]) and "sku_id" not in used_targets:
                        matched_target, conf, reason = "sku_id", 0.88, "样本值全部符合 SKU 编码格式"
                    elif all(re.match(r"^M[-_]?\d+", s, re.I) for s in samples[:5]) and "material_id" in aliases and "material_id" not in used_targets:
                        matched_target, conf, reason = "material_id", 0.88, "样本值符合原料编码格式"
                    elif all(re.match(r"^MO[-_]?\d+", s, re.I) for s in samples[:5]) and "mo_id" in aliases and "mo_id" not in used_targets:
                        matched_target, conf, reason = "mo_id", 0.88, "样本值符合工单编码格式"
                    elif all(_parse_date(s) is not None for s in samples[:5]):
                        for dt_col in ("week_start", "due_date"):
                            if dt_col in aliases and dt_col not in used_targets:
                                matched_target, conf, reason = dt_col, 0.78, "样本值为日期序列（低置信度请复核）"
                                break

            if matched_target:
                used_targets.add(matched_target)
                if matched_target in spec["required"]:
                    req_hits += 1
                else:
                    opt_hits += 1
            col_matches.append({
                "source_col": h,
                "target_field": matched_target,
                "confidence": round(conf, 2),
                "reason": reason,
                "sample": str(rows[0].get(h, ""))[:32] if rows else "",
            })

        req_ratio = req_hits / max(len(spec["required"]), 1)
        score = req_ratio * 10.0 + opt_hits * 0.6
        if score > best_score:
            best_score = score
            best_table = tbl_name
            best_cols = col_matches

    # 识别时间粒度（仅销量表）
    granularity = "weekly"
    granularity_note = "按周度口径直接入库"
    date_col = next((c["source_col"] for c in best_cols if c["target_field"] == "week_start"), "")
    if best_table == "sales_history" and date_col:
        parsed_dates = sorted({d for r in rows[:200] if (d := _parse_date(r.get(date_col))) is not None})
        if len(parsed_dates) >= 3:
            diffs = [(parsed_dates[i + 1] - parsed_dates[i]).days for i in range(len(parsed_dates) - 1)]
            avg_diff = sum(diffs) / len(diffs)
            if avg_diff <= 3.5:
                granularity = "daily"
                granularity_note = f"检测到相邻日期平均间隔 {avg_diff:.1f} 天（日度明细），入库时将自动按周一聚合为周度销量"
            elif avg_diff >= 20:
                granularity = "monthly"
                granularity_note = f"检测到月度粒度（平均间隔 {avg_diff:.0f} 天），请人工确认是否拆分或按月首周入库"

    # 检测单位换算提示（例如表头写“销量(箱)”）
    unit_hint = ""
    qty_col = next((c["source_col"] for c in best_cols if c["target_field"] in ("actual_qty", "on_hand_qty", "plan_qty")), "")
    if qty_col and any(k in qty_col for k in ("箱", "吨", "千件", "万")):
        unit_hint = f"数量列「{qty_col}」包含特殊包装单位字样，如需换算为中台标准件数请填写换算系数（默认 1）"

    overall_conf = round(
        sum(c["confidence"] for c in best_cols if c["target_field"]) / max(sum(1 for c in best_cols if c["target_field"]), 1),
        2,
    )
    return {
        "detected_table": best_table,
        "confidence": overall_conf,
        "columns": best_cols,
        "granularity": granularity,
        "granularity_note": granularity_note,
        "unit_hint": unit_hint,
        "ai_rationale": f"基于表头语义与样本值分布，判定目标中台表为「{CANONICAL_TABLES[best_table]['label']}」。{granularity_note}",
    }


def _llm_refine_mapping(
    conn: sqlite3.Connection,
    headers: list[str],
    rows: list[dict[str, Any]],
    heuristic: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """若已配置真实大模型，则由 LLM 复核并增强表结构理解与字段映射。"""
    sample_rows = [{k: str(v)[:30] for k, v in r.items()} for r in rows[:5]]
    table_catalog = {k: {"label": v["label"], "required": v["required"], "optional": v["optional"]} for k, v in CANONICAL_TABLES.items()}
    sys_prompt = (
        "你是制造业供应链数据中台的 AI 数据架构师。给定一个异构企业上传的原始表格表头与前 5 行样本，"
        "请判断它最匹配的目标中台表，并把每个原始列映射到标准字段，给出 0~1 的置信度、时间粒度(daily/weekly/monthly)与简明中文白盒解释。\n"
        "严格输出纯 JSON，不要包含 Markdown 以外的多余说明：\n"
        '{"detected_table": "sales_history|skus|finished_goods_inventory|bom_items|work_orders", '
        '"granularity": "daily|weekly|monthly", "unit_hint": "", "ai_rationale": "", '
        '"columns": [{"source_col": "", "target_field": "", "confidence": 0.95, "reason": ""}]}'
    )
    user_prompt = json.dumps(
        {"canonical_tables": table_catalog, "headers": headers, "sample_rows": sample_rows, "heuristic_hint": heuristic},
        ensure_ascii=False,
    )
    parsed, mode = llm_client.chat_json(conn, system_prompt=sys_prompt, user_prompt=user_prompt, temperature=0.05)
    if parsed and parsed.get("detected_table") in CANONICAL_TABLES and isinstance(parsed.get("columns"), list):
        # 补全样本预览字段
        by_src = {str(c.get("source_col")): c for c in parsed["columns"] if isinstance(c, dict)}
        merged_cols = []
        for h in headers:
            c = by_src.get(h, {})
            merged_cols.append({
                "source_col": h,
                "target_field": str(c.get("target_field") or ""),
                "confidence": round(float(c.get("confidence") or 0.0), 2),
                "reason": str(c.get("reason") or "AI 语义映射"),
                "sample": str(rows[0].get(h, ""))[:32] if rows else "",
            })
        return {
            "detected_table": str(parsed["detected_table"]),
            "confidence": round(
                sum(x["confidence"] for x in merged_cols if x["target_field"]) / max(sum(1 for x in merged_cols if x["target_field"]), 1),
                2,
            ),
            "columns": merged_cols,
            "granularity": str(parsed.get("granularity") or heuristic["granularity"]),
            "granularity_note": heuristic["granularity_note"],
            "unit_hint": str(parsed.get("unit_hint") or heuristic["unit_hint"]),
            "ai_rationale": str(parsed.get("ai_rationale") or heuristic["ai_rationale"]),
        }, mode
    return heuristic, "local_heuristic"


SUMMARY_ROW_RE = re.compile(r"^(?:合计|总计|小计|汇总|总汇总|grand\s*total|sub\s*total|total)[\s:：]*$", re.IGNORECASE)


def _is_summary_row(row: dict[str, Any]) -> bool:
    """自动识别企业导出表格末尾或分组的合计/小计行，避免污染数据或误报异常。"""
    for val in list(row.values())[:4]:
        s = str(val or "").strip()
        if s and SUMMARY_ROW_RE.match(s):
            return True
    return False


def _scan_row_exceptions(
    conn: sqlite3.Connection,
    table_name: str,
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """试跑行级质量扫描：自动剥离合计/小计汇总行，只挑出真正异常的行供人工例外审核。"""
    mapping = {c["target_field"]: c["source_col"] for c in columns if c["target_field"]}
    known_skus = {str(r["sku_id"]) for r in conn.execute("SELECT sku_id FROM skus").fetchall()}
    exceptions: list[dict[str, Any]] = []
    counts = {
        "total_rows": len(rows),
        "clean_rows": 0,
        "anomaly_rows": 0,
        "stripped_summary_rows": 0,
        "missing_required_fields": 0,
    }

    spec = CANONICAL_TABLES[table_name]
    for req in spec["required"]:
        if req not in mapping:
            counts["missing_required_fields"] += 1

    seen_keys: set[tuple[str, ...]] = set()
    for idx, r in enumerate(rows, start=2):
        if _is_summary_row(r):
            counts["stripped_summary_rows"] += 1
            continue
        row_issues: list[str] = []
        sku_v = str(r.get(mapping.get("sku_id", ""), "") or "").strip()
        if "sku_id" in spec["required"] and not sku_v:
            row_issues.append("缺少 SKU 编码")
        elif sku_v and table_name != "skus" and sku_v not in known_skus:
            row_issues.append(f"中台主数据暂无 {sku_v}（提交时将自动登记为待补全新品）")

        if table_name == "sales_history":
            dt = _parse_date(r.get(mapping.get("week_start", "")))
            qty = _parse_float(r.get(mapping.get("actual_qty", "")))
            if dt is None:
                row_issues.append("日期格式无法解析")
            if qty is None:
                row_issues.append("销量为空（KB-002）")
            elif qty < 0:
                row_issues.append(f"销量为负值 {qty}（KB-003 拦截）")
            ch = str(r.get(mapping.get("channel", ""), "默认渠道") or "默认渠道").strip()
            if sku_v and dt is not None:
                k = (sku_v, dt.isoformat(), ch, str(qty))
                if k in seen_keys:
                    row_issues.append("疑似重复单据（KB-001）")
                seen_keys.add(k)
        elif table_name == "finished_goods_inventory":
            q = _parse_float(r.get(mapping.get("on_hand_qty", "")))
            if q is None or q < 0:
                row_issues.append("在库数量无效或为负")
        elif table_name == "bom_items":
            q = _parse_float(r.get(mapping.get("qty_per_unit", "")))
            if q is None or q <= 0:
                row_issues.append("BOM 单耗必须为正数")

        if row_issues:
            counts["anomaly_rows"] += 1
            if len(exceptions) < 25:
                exceptions.append({
                    "row_no": idx,
                    "sku_id": sku_v or "—",
                    "issues": row_issues,
                    "raw_preview": {k: str(v)[:24] for k, v in list(r.items())[:5]},
                })
        else:
            counts["clean_rows"] += 1

    return exceptions, counts


def preview_heterogeneous_file(
    conn: sqlite3.Connection,
    *,
    filename: str,
    content: bytes,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """AI 异构数据接入第 1 步：自动探测表结构、匹配企业配方、分层展示高置信自动项与低置信例外项。"""
    headers, rows, sheets, chosen_sheet = _read_tabular_bytes(filename, content, sheet_name=sheet_name)
    if not headers or not rows:
        raise ValueError("未读取到有效表头或数据行")

    fp = _header_fingerprint(headers)
    plan_id = ledger.start_run(conn, question=f"AI 异构数据接入探测：{filename} ({chosen_sheet})", context={"rows": len(rows)}, mode="ingestion_harness")

    recipe = conn.execute("SELECT * FROM ingestion_recipes WHERE header_fingerprint = ?", (fp,)).fetchone()
    recipe_id = ""
    ai_mode = "recipe_reuse"
    if recipe is not None:
        saved_map = json.loads(str(recipe["mapping_json"] or "{}"))
        cols = [
            {
                "source_col": h,
                "target_field": str(saved_map.get(h, "")),
                "confidence": 1.0 if saved_map.get(h) else 0.0,
                "reason": f"命中企业已沉淀配方「{recipe['recipe_name']}」自动映射",
                "sample": str(rows[0].get(h, ""))[:32],
            }
            for h in headers
        ]
        plan = {
            "detected_table": str(recipe["target_table"]),
            "confidence": 1.0,
            "columns": cols,
            "granularity": str(recipe["granularity"] or "weekly"),
            "granularity_note": f"沿用配方粒度：{recipe['granularity']}",
            "unit_hint": "",
            "ai_rationale": f"检测到表头指纹与企业历史配方「{recipe['recipe_name']}」完全一致（累计复用 {int(recipe['hit_count']) + 1} 次），高置信字段已自动放行。",
        }
        recipe_id = str(recipe["recipe_id"])
    else:
        heur = _heuristic_match(headers, rows)
        plan, ai_mode = _llm_refine_mapping(conn, headers, rows, heur)

    exceptions, row_stats = _scan_row_exceptions(conn, plan["detected_table"], plan["columns"], rows)
    auto_mapped = [c for c in plan["columns"] if c["target_field"] and c["confidence"] >= 0.85]
    review_columns = [c for c in plan["columns"] if not c["target_field"] or c["confidence"] < 0.85]

    job_id = f"ING-{uuid.uuid4().hex[:8].upper()}"
    # 序列化原始行（上限 2000 行防 DB 膨胀）
    serializable_rows = [
        {k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in r.items()}
        for r in rows[:2000]
    ]
    conn.execute(
        """
        INSERT INTO ingestion_jobs
        (job_id, filename, sheet_name, header_fingerprint, detected_table, confidence, granularity,
         status, plan_json, raw_rows_json, exceptions_json, recipe_id, ai_mode, created_at)
        VALUES (?,?,?,?,?,?,?,'preview',?,?,?,?,?,?)
        """,
        (
            job_id, filename, chosen_sheet, fp, plan["detected_table"], plan["confidence"],
            plan["granularity"], json.dumps(plan, ensure_ascii=False),
            json.dumps(serializable_rows, ensure_ascii=False, default=str),
            json.dumps(exceptions, ensure_ascii=False), recipe_id, ai_mode, now_iso(),
        ),
    )

    ledger.record_action(
        conn, plan_id=plan_id, step_index=1, tool_name="ai_ingestion_probe",
        args={"filename": filename, "sheet": chosen_sheet, "headers": headers},
        output_summary=f"table={plan['detected_table']} conf={plan['confidence']} auto={len(auto_mapped)} review={len(review_columns)} anomalies={row_stats['anomaly_rows']}",
        status="ok",
    )
    ledger.finish_run(conn, plan_id=plan_id, status="ok", answer={"job_id": job_id, "table": plan["detected_table"]}, elapsed_ms=10)

    return {
        "job_id": job_id,
        "filename": filename,
        "sheets": sheets,
        "sheet_name": chosen_sheet,
        "header_fingerprint": fp,
        "recipe_matched": bool(recipe_id),
        "recipe_id": recipe_id,
        "ai_mode": ai_mode,
        "detected_table": plan["detected_table"],
        "detected_table_label": CANONICAL_TABLES[plan["detected_table"]]["label"],
        "confidence": plan["confidence"],
        "granularity": plan["granularity"],
        "granularity_note": plan["granularity_note"],
        "unit_hint": plan["unit_hint"],
        "ai_rationale": plan["ai_rationale"],
        "auto_mapped": auto_mapped,
        "review_columns": review_columns,
        "all_columns": plan["columns"],
        "row_stats": row_stats,
        "exceptions": exceptions,
        "canonical_tables": {k: {"label": v["label"], "required": v["required"], "optional": v["optional"]} for k, v in CANONICAL_TABLES.items()},
    }


def commit_ingestion_job(
    conn: sqlite3.Connection,
    *,
    job_id: str,
    target_table: str | None = None,
    column_mapping: dict[str, str] | None = None,
    granularity: str | None = None,
    unit_multiplier: float = 1.0,
    skip_anomalies: bool = True,
    save_recipe: bool = True,
    recipe_name: str = "",
    actor: str = "计划员",
) -> dict[str, Any]:
    """人工确认例外项后正式写入统一数据中台，并沉淀企业接入配方与自动刷新画像。"""
    job = conn.execute("SELECT * FROM ingestion_jobs WHERE job_id = ?", (job_id,)).fetchone()
    if job is None:
        raise ValueError(f"未找到数据接入任务：{job_id}")
    if str(job["status"]) == "committed":
        raise ValueError(f"任务 {job_id} 已提交入库，请勿重复提交")

    plan = json.loads(str(job["plan_json"] or "{}"))
    rows: list[dict[str, Any]] = json.loads(str(job["raw_rows_json"] or "[]"))
    tbl = target_table or str(job["detected_table"])
    if tbl not in CANONICAL_TABLES:
        raise ValueError(f"未知目标中台表：{tbl}")

    # column_mapping: {source_col: target_field}
    src_to_tgt: dict[str, str] = {}
    if column_mapping:
        src_to_tgt = {k: v for k, v in column_mapping.items() if v}
    else:
        for c in plan.get("columns", []):
            if c.get("target_field"):
                src_to_tgt[str(c["source_col"])] = str(c["target_field"])

    tgt_to_src = {v: k for k, v in src_to_tgt.items()}
    missing_req = [req for req in CANONICAL_TABLES[tbl]["required"] if req not in tgt_to_src]
    if missing_req:
        raise ValueError(f"缺少必填标准字段映射：{', '.join(missing_req)}")

    gran = granularity or str(job["granularity"] or "weekly")
    mult = float(unit_multiplier) if unit_multiplier and unit_multiplier > 0 else 1.0
    ts = now_iso()
    batch_id = f"B{ts[:10].replace('-', '')}-{uuid.uuid4().hex[:4].upper()}"
    inserted = 0
    updated = 0
    skipped = 0
    stripped_summary = 0
    affected_skus: set[str] = set()

    # 预先剥离合计/小计行
    data_rows: list[dict[str, Any]] = []
    for r in rows:
        if _is_summary_row(r):
            stripped_summary += 1
        else:
            data_rows.append(r)

    if tbl == "sales_history":
        # 若为日度粒度，先自动按 (sku_id, 周一, channel) 汇总为周度销量
        agg: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(lambda: {"qty": 0.0, "stockout": 0, "sku_name": ""})
        seen_raw: set[tuple[str, str, str, float]] = set()
        for r in data_rows:
            sku_v = str(r.get(tgt_to_src["sku_id"], "") or "").strip()
            dt = _parse_date(r.get(tgt_to_src["week_start"]))
            qty = _parse_float(r.get(tgt_to_src["actual_qty"]))
            ch = str(r.get(tgt_to_src.get("channel", ""), "默认渠道") or "默认渠道").strip()
            sk_name = str(r.get(tgt_to_src.get("sku_name", ""), "") or "").strip()
            so_days = int(_parse_float(r.get(tgt_to_src.get("stockout_days", ""))) or 0)

            if not sku_v or dt is None or qty is None or qty < 0:
                skipped += 1
                continue
            dup_key = (sku_v, dt.isoformat(), ch, qty)
            if skip_anomalies and dup_key in seen_raw:
                skipped += 1
                continue
            seen_raw.add(dup_key)

            wk = _to_monday(dt)
            bucket = agg[(sku_v, wk, ch)]
            bucket["qty"] += qty * mult
            bucket["stockout"] = min(7, bucket["stockout"] + so_days)
            if sk_name:
                bucket["sku_name"] = sk_name
            affected_skus.add(sku_v)

        known_skus = {str(x["sku_id"]) for x in conn.execute("SELECT sku_id FROM skus").fetchall()}
        for (sku_v, wk, ch), b in agg.items():
            if sku_v not in known_skus:
                conn.execute(
                    "INSERT OR IGNORE INTO skus (sku_id, sku_name, category, main_channel, main_line, factory_code, unit, status, demand_class) "
                    "VALUES (?, ?, '新接入品类', ?, 'L1', 'F1', '件', '在售', 'C-Z')",
                    (sku_v, b["sku_name"] or sku_v, ch),
                )
                known_skus.add(sku_v)
            wk_end = (date.fromisoformat(wk) + timedelta(days=6)).isoformat()
            q_val = round(b["qty"], 1)

            # 幂等 Upsert：若同一 (sku_id, week_start, channel) 已存在非重复记录则原地覆盖更新，防止重复导入翻倍双计
            existing = conn.execute(
                "SELECT id FROM sales_history WHERE sku_id = ? AND week_start = ? AND channel = ? AND is_duplicate = '否' LIMIT 1",
                (sku_v, wk, ch),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    """
                    UPDATE sales_history
                    SET order_qty = ?, raw_qty = ?, clean_adj = 0.0, actual_qty = ?,
                        stockout_days = ?, quality_flag = '正常', anomaly_note = ?
                    WHERE id = ?
                    """,
                    (q_val, q_val, q_val, b["stockout"], f"AI幂等更新({job_id}/{batch_id})", int(existing["id"])),
                )
                updated += 1
            else:
                conn.execute(
                    """
                    INSERT INTO sales_history
                    (week_start, week_end, sku_id, sku_name, category, channel,
                     order_qty, raw_qty, clean_adj, actual_qty, stockout_days, is_duplicate, quality_flag, anomaly_note)
                    VALUES (?, ?, ?, ?, '', ?, ?, ?, 0.0, ?, ?, '否', '正常', ?)
                    """,
                    (wk, wk_end, sku_v, b["sku_name"] or sku_v, ch, q_val, q_val, q_val, b["stockout"], f"AI接入({job_id}/{batch_id})"),
                )
                inserted += 1

        cleaning.run_cleaning_pipeline(conn, batch_id)

    elif tbl == "skus":
        for r in data_rows:
            sku_v = str(r.get(tgt_to_src["sku_id"], "") or "").strip()
            name_v = str(r.get(tgt_to_src["sku_name"], "") or "").strip()
            if not sku_v or not name_v:
                skipped += 1
                continue
            conn.execute(
                """
                INSERT INTO skus (sku_id, sku_name, category, main_line, factory_code, main_channel, unit, status, demand_class)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(sku_id) DO UPDATE SET
                    sku_name = excluded.sku_name,
                    category = COALESCE(NULLIF(excluded.category, ''), skus.category),
                    main_line = COALESCE(NULLIF(excluded.main_line, ''), skus.main_line),
                    main_channel = COALESCE(NULLIF(excluded.main_channel, ''), skus.main_channel)
                """,
                (
                    sku_v, name_v,
                    str(r.get(tgt_to_src.get("category", ""), "通用") or "通用").strip(),
                    str(r.get(tgt_to_src.get("main_line", ""), "L1") or "L1").strip(),
                    str(r.get(tgt_to_src.get("factory_code", ""), "F1") or "F1").strip(),
                    str(r.get(tgt_to_src.get("main_channel", ""), "电商") or "电商").strip(),
                    str(r.get(tgt_to_src.get("unit", ""), "件") or "件").strip(),
                    str(r.get(tgt_to_src.get("status", ""), "在售") or "在售").strip(),
                    str(r.get(tgt_to_src.get("demand_class", ""), "B-Y") or "B-Y").strip(),
                ),
            )
            affected_skus.add(sku_v)
            inserted += 1

    elif tbl == "finished_goods_inventory":
        for r in data_rows:
            sku_v = str(r.get(tgt_to_src["sku_id"], "") or "").strip()
            qty = _parse_float(r.get(tgt_to_src["on_hand_qty"]))
            if not sku_v or qty is None or qty < 0:
                skipped += 1
                continue
            safety = _parse_float(r.get(tgt_to_src.get("safety_stock", ""))) or 0.0
            in_tr = _parse_float(r.get(tgt_to_src.get("in_transit_qty", ""))) or 0.0
            conn.execute(
                """
                INSERT INTO finished_goods_inventory (sku_id, sku_name, on_hand, in_transit, safety_stock, avg_wk_demand, coverage_weeks, status)
                VALUES (?, ?, ?, ?, ?, 1000, ?, '充足')
                ON CONFLICT(sku_id) DO UPDATE SET
                    on_hand = excluded.on_hand,
                    in_transit = excluded.in_transit,
                    safety_stock = CASE WHEN excluded.safety_stock > 0 THEN excluded.safety_stock ELSE finished_goods_inventory.safety_stock END
                """,
                (sku_v, sku_v, round(qty * mult, 1), round(in_tr * mult, 1), round(safety * mult, 1), round((qty * mult) / 1000.0, 2)),
            )
            affected_skus.add(sku_v)
            inserted += 1

    elif tbl == "bom_items":
        for r in data_rows:
            sku_v = str(r.get(tgt_to_src["sku_id"], "") or "").strip()
            mat_v = str(r.get(tgt_to_src["material_id"], "") or "").strip()
            q = _parse_float(r.get(tgt_to_src["qty_per_unit"]))
            if not sku_v or not mat_v or q is None or q <= 0:
                skipped += 1
                continue
            mname = str(r.get(tgt_to_src.get("material_name", ""), mat_v) or mat_v).strip()
            unit_v = str(r.get(tgt_to_src.get("unit", ""), "kg") or "kg").strip()
            conn.execute("INSERT OR IGNORE INTO materials (material_id, material_name, unit, supplier, lead_time_days) VALUES (?,?,?,'待补全',7)", (mat_v, mname, unit_v))
            conn.execute(
                """
                INSERT INTO bom_items (sku_id, sku_name, material_id, material_name, unit, usage_per_unit)
                VALUES (?,?,?,?,?,?)
                ON CONFLICT(sku_id, material_id) DO UPDATE SET
                    sku_name=excluded.sku_name, material_name=excluded.material_name,
                    unit=excluded.unit, usage_per_unit=excluded.usage_per_unit
                """,
                (sku_v, sku_v, mat_v, mname, unit_v, round(q * mult, 4)),
            )
            affected_skus.add(sku_v)
            inserted += 1

    elif tbl == "work_orders":
        for r in data_rows:
            mo_v = str(r.get(tgt_to_src["mo_id"], "") or "").strip()
            sku_v = str(r.get(tgt_to_src["sku_id"], "") or "").strip()
            qty = _parse_float(r.get(tgt_to_src["plan_qty"]))
            due = _parse_date(r.get(tgt_to_src["due_date"]))
            if not mo_v or not sku_v or qty is None or qty <= 0 or due is None:
                skipped += 1
                continue
            line_c = str(r.get(tgt_to_src.get("line_code", ""), "L1") or "L1").strip()
            prio = str(r.get(tgt_to_src.get("priority", ""), "中") or "中").strip()
            kit = str(r.get(tgt_to_src.get("kitting_status", ""), "齐套") or "齐套").strip()
            conn.execute(
                """
                INSERT INTO work_orders
                (mo_id, sku_id, sku_name, line_code, line_name, factory_code, plan_qty, plan_hours, due_date, priority, kitting_status)
                VALUES (?, ?, ?, ?, ?, 'F1', ?, ?, ?, ?, ?)
                ON CONFLICT(mo_id) DO UPDATE SET
                    sku_id=excluded.sku_id, sku_name=excluded.sku_name,
                    line_code=excluded.line_code, line_name=excluded.line_name,
                    plan_qty=excluded.plan_qty, plan_hours=excluded.plan_hours,
                    due_date=excluded.due_date, priority=excluded.priority, kitting_status=excluded.kitting_status
                """,
                (mo_v, sku_v, sku_v, line_c, line_c, round(qty * mult, 1), round((qty * mult) / 100.0, 2), due.isoformat(), prio, kit),
            )
            affected_skus.add(sku_v)
            inserted += 1

    # 沉淀企业接入配方（下次同表头指纹自动命中）
    saved_recipe_id = str(job["recipe_id"] or "")
    if save_recipe:
        fp = str(job["header_fingerprint"])
        existing_r = conn.execute("SELECT recipe_id, hit_count FROM ingestion_recipes WHERE header_fingerprint = ?", (fp,)).fetchone()
        if existing_r:
            saved_recipe_id = str(existing_r["recipe_id"])
            conn.execute(
                "UPDATE ingestion_recipes SET mapping_json=?, granularity=?, target_table=?, hit_count=hit_count+1, updated_at=? WHERE recipe_id=?",
                (json.dumps(src_to_tgt, ensure_ascii=False), gran, tbl, ts, saved_recipe_id),
            )
        else:
            saved_recipe_id = f"RCP-{uuid.uuid4().hex[:6].upper()}"
            rname = recipe_name.strip() or f"{job['filename']} → {CANONICAL_TABLES[tbl]['label']}"
            conn.execute(
                """
                INSERT INTO ingestion_recipes
                (recipe_id, recipe_name, header_fingerprint, target_table, mapping_json, granularity, unit_rules_json, created_by, hit_count, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,1,?,?)
                """,
                (saved_recipe_id, rname, fp, tbl, json.dumps(src_to_tgt, ensure_ascii=False), gran, json.dumps({"multiplier": mult}), actor, ts, ts),
            )

    conn.execute(
        "UPDATE ingestion_jobs SET status='committed', detected_table=?, granularity=?, recipe_id=?, committed_at=? WHERE job_id=?",
        (tbl, gran, saved_recipe_id, ts, job_id),
    )
    conn.execute(
        "INSERT INTO pipeline_batches (batch_id, batch_type, started_at, ended_at, duration, status, input_desc, output_desc, anomaly_cnt, notes) "
        "VALUES (?,'AI异构接入',?,?,'1s','成功',?,?,?,?)",
        (batch_id, ts, ts, f"{job['filename']} ({len(rows)}行)", f"{tbl} 写入 {inserted} 条", skipped, f"配方 {saved_recipe_id or '无'}"),
    )
    append_audit(
        conn, actor=actor, action_type="AI异构数据入库", target_obj=f"{job['filename']} → {tbl}",
        before_val=f"原始 {len(rows)} 行 ({gran})", after_val=f"入库 {inserted} 条 / 拦截跳过 {skipped} 条",
        approval_status="已生效", notes=f"任务 {job_id}，沉淀配方 {saved_recipe_id}",
    )

    # 若导入影响了工单、商品主数据、成品库存或 BOM，自动失效旧排程缓存以立即联动最新真实数据重排
    if tbl in ("work_orders", "skus", "finished_goods_inventory", "bom_items") and inserted > 0:
        conn.execute("DELETE FROM active_aps_meta")
        conn.execute("DELETE FROM active_aps_schedule")

    # 联动刷新 SKU 画像档案库
    prof_res = profiles.generate_profiles_for_batch(conn, batch_id, generated_by=f"ingestion-trigger:{job['ai_mode']}")

    return {
        "job_id": job_id,
        "batch_id": batch_id,
        "target_table": tbl,
        "granularity": gran,
        "inserted_rows": inserted,
        "updated_rows": updated,
        "skipped_rows": skipped,
        "stripped_summary_rows": stripped_summary,
        "affected_skus": sorted(affected_skus),
        "saved_recipe_id": saved_recipe_id,
        "refreshed_profiles": prof_res["generated_profiles"],
    }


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
