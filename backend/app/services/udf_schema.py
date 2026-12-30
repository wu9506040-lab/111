"""Wave P3 租户自定义工程属性（UDF Schema）与通用属性驱动非对称换线矩阵。"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from backend.app.db.cache import bump_write_version
from backend.app.db.connection import append_audit, now_iso

VALID_ENTITY_TYPES: tuple[str, ...] = ("sku", "line", "work_order")
VALID_DATA_TYPES: tuple[str, ...] = ("text", "number", "enum", "boolean")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


def list_udf_definitions(conn: sqlite3.Connection, entity_type: str | None = None) -> list[dict[str, Any]]:
    et = str(entity_type or "").strip().lower()
    try:
        rows = conn.execute(
            "SELECT * FROM entity_custom_attributes WHERE (? = '' OR entity_type = ?) ORDER BY entity_type ASC, id ASC",
            (et, et),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["enum_options"] = json.loads(d.pop("enum_options_json", "[]") or "[]")
        d["is_changeover_dim"] = bool(int(d.get("is_changeover_dim") or 0))
        d["show_in_table"] = bool(int(d.get("show_in_table") or 0))
        out.append(d)
    return out


def upsert_udf_definition(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    et = str(data.get("entity_type") or "sku").strip().lower()
    if et not in VALID_ENTITY_TYPES:
        raise ValueError(f"非法实体类型「{et}」，仅支持 {'/'.join(VALID_ENTITY_TYPES)}")
    ak = str(data.get("attr_key") or "").strip().lower()
    if not _KEY_RE.match(ak):
        raise ValueError("attr_key 须以小写字母开头，仅含小写字母/数字/下划线（2–32 位）")
    label = str(data.get("attr_label") or "").strip()
    if not label:
        raise ValueError("attr_label 不能为空")
    dt = str(data.get("data_type") or "text").strip().lower()
    if dt not in VALID_DATA_TYPES:
        raise ValueError(f"非法字段类型「{dt}」，仅支持 {'/'.join(VALID_DATA_TYPES)}")
    opts = [str(x).strip() for x in (data.get("enum_options") or []) if str(x).strip()]
    if dt == "enum" and not opts:
        raise ValueError("enum 类型必须提供至少一个 enum_options 可选值")
    is_chg = 1 if data.get("is_changeover_dim") else 0
    show_t = 1 if data.get("show_in_table", True) else 0
    conn.execute(
        """
        INSERT INTO entity_custom_attributes (entity_type, attr_key, attr_label, data_type, enum_options_json, is_changeover_dim, show_in_table, default_val, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(entity_type, attr_key) DO UPDATE SET
            attr_label = excluded.attr_label, data_type = excluded.data_type, enum_options_json = excluded.enum_options_json,
            is_changeover_dim = excluded.is_changeover_dim, show_in_table = excluded.show_in_table, default_val = excluded.default_val, updated_at = excluded.updated_at
        """,
        (et, ak, label, dt, json.dumps(opts, ensure_ascii=False), is_chg, show_t, str(data.get("default_val") or ""), now_iso()),
    )
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="维护自定义属性定义", target_obj=f"{et}.{ak}", before_val="", after_val=f"{label} ({dt})", approval_status="已生效", notes="Wave P3 UDF")
    return next(x for x in list_udf_definitions(conn, entity_type=et) if x["attr_key"] == ak)


def delete_udf_definition(conn: sqlite3.Connection, entity_type: str, attr_key: str, *, actor: str = "数据管理员") -> dict[str, Any]:
    et, ak = str(entity_type or "").strip().lower(), str(attr_key or "").strip().lower()
    if not conn.execute("SELECT 1 FROM entity_custom_attributes WHERE entity_type = ? AND attr_key = ?", (et, ak)).fetchone():
        raise ValueError(f"自定义属性 {et}.{ak} 不存在")
    conn.execute("DELETE FROM entity_custom_attributes WHERE entity_type = ? AND attr_key = ?", (et, ak))
    conn.execute("DELETE FROM custom_attribute_values WHERE entity_type = ? AND attr_key = ?", (et, ak))
    conn.execute("DELETE FROM attr_changeover_rules WHERE attr_key = ?", (ak,))
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除自定义属性定义", target_obj=f"{et}.{ak}", before_val=ak, after_val="已删除", approval_status="已生效", notes="Wave P3 UDF")
    return {"deleted": True, "entity_type": et, "attr_key": ak}


def get_entity_udf_values(conn: sqlite3.Connection, entity_type: str, entity_id: str | None = None) -> dict[str, dict[str, str]]:
    et = str(entity_type or "").strip().lower()
    eid = str(entity_id or "").strip()
    try:
        rows = conn.execute(
            "SELECT entity_id, attr_key, attr_value FROM custom_attribute_values WHERE entity_type = ? AND (? = '' OR entity_id = ?)",
            (et, eid, eid),
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    out: dict[str, dict[str, str]] = {}
    for r in rows:
        out.setdefault(str(r["entity_id"]), {})[str(r["attr_key"])] = str(r["attr_value"])
    return out


def set_entity_udf_values(conn: sqlite3.Connection, entity_type: str, entity_id: str, values: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, str]:
    et, eid = str(entity_type or "").strip().lower(), str(entity_id or "").strip()
    if et not in VALID_ENTITY_TYPES or not eid:
        raise ValueError("entity_type 或 entity_id 非法")
    defs = {d["attr_key"]: d for d in list_udf_definitions(conn, entity_type=et)}
    saved: dict[str, str] = {}
    for ak, raw_v in (values or {}).items():
        if ak not in defs:
            raise ValueError(f"未定义的自定义属性「{et}.{ak}」")
        d = defs[ak]
        val_s = "" if raw_v is None else str(raw_v).strip()
        dt = d["data_type"]
        if val_s != "":
            if dt == "number":
                float(val_s)
            elif dt == "enum" and val_s not in d["enum_options"]:
                raise ValueError(f"属性「{ak}」值「{val_s}」不在允许枚举 {d['enum_options']} 内")
            elif dt == "boolean" and val_s.lower() not in ("true", "false", "1", "0"):
                raise ValueError(f"布尔属性「{ak}」仅支持 true/false/1/0")
        conn.execute(
            """
            INSERT INTO custom_attribute_values (entity_type, entity_id, attr_key, attr_value, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(entity_type, entity_id, attr_key) DO UPDATE SET attr_value = excluded.attr_value, updated_at = excluded.updated_at
            """,
            (et, eid, ak, val_s, now_iso()),
        )
        saved[ak] = val_s
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="更新自定义属性值", target_obj=f"{et}:{eid}", before_val="", after_val=json.dumps(saved, ensure_ascii=False), approval_status="已生效", notes="Wave P3 UDF")
    return saved


def list_attr_changeover_rules(conn: sqlite3.Connection, attr_key: str | None = None) -> list[dict[str, Any]]:
    ak = str(attr_key or "").strip().lower()
    try:
        rows = conn.execute(
            "SELECT * FROM attr_changeover_rules WHERE (? = '' OR attr_key = ?) ORDER BY attr_key ASC, from_val ASC, to_val ASC",
            (ak, ak),
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    out = [dict(r) for r in rows]
    for r in out:
        r["requires_clean"] = bool(int(r.get("requires_clean") or 0))
    return out


def upsert_attr_changeover_rule(conn: sqlite3.Connection, data: dict[str, Any], *, actor: str = "数据管理员") -> dict[str, Any]:
    ak = str(data.get("attr_key") or "").strip().lower()
    fv, tv = str(data.get("from_val") or "").strip(), str(data.get("to_val") or "").strip()
    if not ak or not fv or not tv:
        raise ValueError("attr_key、from_val、to_val 均为必填")
    defs = {d["attr_key"]: d for d in list_udf_definitions(conn, entity_type="sku")}
    if ak not in defs:
        raise ValueError(f"属性「{ak}」尚未在 sku 自定义属性中定义")
    mins = float(data.get("changeover_min") if data.get("changeover_min") is not None else 15.0)
    if mins < 0:
        raise ValueError("changeover_min 不能为负数")
    rc = 1 if data.get("requires_clean") else 0
    conn.execute(
        """
        INSERT INTO attr_changeover_rules (attr_key, from_val, to_val, changeover_min, requires_clean, notes, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(attr_key, from_val, to_val) DO UPDATE SET
            changeover_min = excluded.changeover_min, requires_clean = excluded.requires_clean, notes = excluded.notes, updated_at = excluded.updated_at
        """,
        (ak, fv, tv, mins, rc, str(data.get("notes") or "").strip(), now_iso()),
    )
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="维护属性换线规则", target_obj=f"{ak}:{fv}->{tv}", before_val="", after_val=f"{mins}m clean={rc}", approval_status="已生效", notes="Wave P3 换线矩阵")
    row = dict(conn.execute("SELECT * FROM attr_changeover_rules WHERE attr_key = ? AND from_val = ? AND to_val = ?", (ak, fv, tv)).fetchone())
    row["requires_clean"] = bool(rc)
    return row


def delete_attr_changeover_rule(conn: sqlite3.Connection, rule_id: int, *, actor: str = "数据管理员") -> dict[str, Any]:
    row = conn.execute("SELECT attr_key, from_val, to_val FROM attr_changeover_rules WHERE id = ?", (int(rule_id),)).fetchone()
    if not row:
        raise ValueError(f"换线规则 {rule_id} 不存在")
    conn.execute("DELETE FROM attr_changeover_rules WHERE id = ?", (int(rule_id),))
    bump_write_version(conn)
    append_audit(conn, actor=actor, action_type="删除属性换线规则", target_obj=f"{row['attr_key']}:{row['from_val']}->{row['to_val']}", before_val=str(rule_id), after_val="已删除", approval_status="已生效", notes="Wave P3 换线矩阵")
    return {"deleted": True, "id": int(rule_id)}


def compute_attribute_changeover(conn: sqlite3.Connection, from_sku_id: str, to_sku_id: str) -> dict[str, Any]:
    """通用属性驱动非对称换线耗时计算（A→B 可不同于 B→A，零行业硬编码）。"""
    dims = [d for d in list_udf_definitions(conn, entity_type="sku") if d["is_changeover_dim"]]
    vals = get_entity_udf_values(conn, "sku")
    f_vals, t_vals = vals.get(str(from_sku_id), {}), vals.get(str(to_sku_id), {})
    rules_map = {(r["attr_key"], r["from_val"], r["to_val"]): r for r in list_attr_changeover_rules(conn)}

    total_min, req_clean = 0.0, False
    matched: list[dict[str, Any]] = []
    for d in dims:
        ak = d["attr_key"]
        fv, tv = f_vals.get(ak, ""), t_vals.get(ak, "")
        if fv == tv:
            continue
        hit = (
            rules_map.get((ak, fv, tv))
            or rules_map.get((ak, "*", tv))
            or rules_map.get((ak, fv, "*"))
            or rules_map.get((ak, "*", "*"))
        )
        if hit:
            cm = float(hit["changeover_min"] or 0.0)
            rc = bool(hit["requires_clean"])
            total_min += cm
            req_clean = req_clean or rc
            matched.append({"attr_key": ak, "attr_label": d["attr_label"], "from_val": fv, "to_val": tv, "changeover_min": cm, "requires_clean": rc})
    return {"from_sku_id": str(from_sku_id), "to_sku_id": str(to_sku_id), "total_changeover_min": round(total_min, 1), "requires_clean": req_clean, "matched_rules": matched}
