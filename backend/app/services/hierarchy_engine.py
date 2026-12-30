"""Wave P4 动态多维计划层级与自顶向下守恒分摊引擎（Leaf Domain Service）。

支持组织 (org)、产品 (product)、渠道 (channel)、地理 (geo) 四维动态树：
- CRUD（严格防自父级、防环引用、防误删含子节点父项）；
- 自底向上聚合（Roll-up）；
- 自顶向下守恒分摊（Top-Down Disaggregation，支持按权重/等分及锁定子节点，严格守恒）。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from backend.app.db.adapter import is_readonly_conn, table_exists
from backend.app.db.connection import now_iso

_LOG = logging.getLogger(__name__)

VALID_DIMS: tuple[str, ...] = ("org", "product", "channel", "geo")


def _validate_dim(dim: str) -> str:
    clean = (dim or "").strip().lower()
    if clean not in VALID_DIMS:
        raise ValueError(f"不支持的层级维度「{dim}」，可选：{', '.join(VALID_DIMS)}")
    return clean


def _ensure_table_write(conn: Any) -> None:
    if is_readonly_conn(conn):
        return
    from backend.app.db.migrations import ensure_v15_6_wave_p4_schema

    ensure_v15_6_wave_p4_schema(conn)


def _row_to_node(row: Any) -> dict[str, Any]:
    raw_attrs = row["attrs_json"] if row["attrs_json"] else "{}"
    try:
        attrs = json.loads(str(raw_attrs))
        if not isinstance(attrs, dict):
            attrs = {}
    except (json.JSONDecodeError, TypeError):
        attrs = {}
    return {
        "id": int(row["id"]),
        "dim": str(row["dim"]),
        "node_id": str(row["node_id"]),
        "node_name": str(row["node_name"]),
        "parent_id": str(row["parent_id"] or ""),
        "level": int(row["level"] or 1),
        "weight": float(row["weight"] if row["weight"] is not None else 1.0),
        "attrs": attrs,
        "updated_at": str(row["updated_at"] or ""),
    }


def list_hierarchy_nodes(conn: Any, dim: str) -> list[dict[str, Any]]:
    """列出指定维度的全部层级节点（只读安全）。"""
    clean_dim = _validate_dim(dim)
    if not table_exists(conn, "hierarchy_nodes"):
        return []
    rows = conn.execute(
        """
        SELECT id, dim, node_id, node_name, parent_id, level, weight, attrs_json, updated_at
        FROM hierarchy_nodes
        WHERE dim = ?
        ORDER BY level ASC, node_id ASC
        """,
        (clean_dim,),
    ).fetchall()
    return [_row_to_node(r) for r in rows]


def _check_no_cycle(nodes_by_id: dict[str, dict[str, Any]], node_id: str, parent_id: str) -> None:
    visited: set[str] = {node_id}
    cursor = parent_id
    while cursor:
        if cursor in visited:
            raise ValueError(f"检测到层级循环引用：{node_id} 不能挂在子孙节点「{cursor}」下")
        visited.add(cursor)
        parent_node = nodes_by_id.get(cursor)
        if not parent_node:
            break
        cursor = parent_node["parent_id"]


def _recompute_descendant_levels(conn: Any, clean_dim: str) -> None:
    nodes = list_hierarchy_nodes(conn, clean_dim)
    by_id = {n["node_id"]: n for n in nodes}
    children_map: dict[str, list[str]] = {}
    roots: list[str] = []
    for n in nodes:
        pid = n["parent_id"]
        if pid and pid in by_id:
            children_map.setdefault(pid, []).append(n["node_id"])
        else:
            roots.append(n["node_id"])

    stack: list[tuple[str, int]] = [(rid, 1) for rid in roots]
    while stack:
        nid, lvl = stack.pop()
        if by_id[nid]["level"] != lvl:
            conn.execute(
                "UPDATE hierarchy_nodes SET level = ? WHERE dim = ? AND node_id = ?",
                (lvl, clean_dim, nid),
            )
        for cid in children_map.get(nid, []):
            stack.append((cid, lvl + 1))


def upsert_hierarchy_node(conn: Any, payload: dict[str, Any], *, actor: str = "系统") -> dict[str, Any]:
    """新增或更新层级节点，严格校验父节点存在、无自引用、无环。"""
    _ = actor
    _ensure_table_write(conn)
    clean_dim = _validate_dim(str(payload.get("dim") or ""))
    node_id = str(payload.get("node_id") or "").strip()
    node_name = str(payload.get("node_name") or "").strip()
    parent_id = str(payload.get("parent_id") or "").strip()
    if not node_id:
        raise ValueError("node_id 不能为空")
    if not node_name:
        raise ValueError("node_name 不能为空")
    weight = float(payload.get("weight") if payload.get("weight") is not None else 1.0)
    if weight < 0:
        raise ValueError("节点权重 weight 不能为负数")
    if parent_id == node_id:
        raise ValueError(f"节点「{node_id}」不能将自身设为父节点")

    existing = list_hierarchy_nodes(conn, clean_dim)
    by_id = {n["node_id"]: n for n in existing}

    level = 1
    if parent_id:
        parent_node = by_id.get(parent_id)
        if not parent_node:
            raise ValueError(f"父节点「{parent_id}」在维度「{clean_dim}」中不存在")
        _check_no_cycle(by_id, node_id, parent_id)
        level = int(parent_node["level"]) + 1

    attrs = payload.get("attrs") if isinstance(payload.get("attrs"), dict) else {}
    attrs_json = json.dumps(attrs, ensure_ascii=False)
    ts = now_iso()

    conn.execute(
        """
        INSERT INTO hierarchy_nodes (dim, node_id, node_name, parent_id, level, weight, attrs_json, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(dim, node_id) DO UPDATE SET
            node_name  = excluded.node_name,
            parent_id  = excluded.parent_id,
            level      = excluded.level,
            weight     = excluded.weight,
            attrs_json = excluded.attrs_json,
            updated_at = excluded.updated_at
        """,
        (clean_dim, node_id, node_name, parent_id, level, weight, attrs_json, ts),
    )
    _recompute_descendant_levels(conn, clean_dim)
    row = conn.execute(
        """
        SELECT id, dim, node_id, node_name, parent_id, level, weight, attrs_json, updated_at
        FROM hierarchy_nodes WHERE dim = ? AND node_id = ?
        """,
        (clean_dim, node_id),
    ).fetchone()
    return _row_to_node(row)


def delete_hierarchy_node(conn: Any, dim: str, node_id: str, *, actor: str = "系统") -> dict[str, Any]:
    """删除层级节点；若仍存在子节点则拒绝删除。"""
    _ = actor
    _ensure_table_write(conn)
    clean_dim = _validate_dim(dim)
    nid = (node_id or "").strip()
    if not nid:
        raise ValueError("node_id 不能为空")
    existing = conn.execute(
        "SELECT 1 FROM hierarchy_nodes WHERE dim = ? AND node_id = ?",
        (clean_dim, nid),
    ).fetchone()
    if not existing:
        raise ValueError(f"节点「{nid}」在维度「{clean_dim}」中不存在")
    child_cnt = int(
        conn.execute(
            "SELECT COUNT(*) AS c FROM hierarchy_nodes WHERE dim = ? AND parent_id = ?",
            (clean_dim, nid),
        ).fetchone()["c"]
    )
    if child_cnt > 0:
        raise ValueError(f"节点「{nid}」下仍有 {child_cnt} 个子节点，请先删除或迁移子节点")
    conn.execute("DELETE FROM hierarchy_nodes WHERE dim = ? AND node_id = ?", (clean_dim, nid))
    return {"dim": clean_dim, "deleted_node_id": nid}


def build_hierarchy_tree(conn: Any, dim: str) -> list[dict[str, Any]]:
    """构造嵌套树结构（附带 is_leaf 与 children）。"""
    nodes = list_hierarchy_nodes(conn, dim)
    node_objs: dict[str, dict[str, Any]] = {n["node_id"]: {**n, "children": []} for n in nodes}
    roots: list[dict[str, Any]] = []
    for n in nodes:
        cur = node_objs[n["node_id"]]
        pid = n["parent_id"]
        if pid and pid in node_objs:
            node_objs[pid]["children"].append(cur)
        else:
            roots.append(cur)
    for obj in node_objs.values():
        obj["is_leaf"] = len(obj["children"]) == 0
    return roots


def rollup_metrics(conn: Any, dim: str, leaf_values: dict[str, float]) -> dict[str, Any]:
    """自底向上聚合：将叶子节点指标精确汇总至各级父节点。"""
    clean_dim = _validate_dim(dim)
    nodes = list_hierarchy_nodes(conn, clean_dim)
    by_id = {n["node_id"]: n for n in nodes}
    children_map: dict[str, list[str]] = {}
    roots: list[str] = []
    for n in nodes:
        pid = n["parent_id"]
        if pid and pid in by_id:
            children_map.setdefault(pid, []).append(n["node_id"])
        else:
            roots.append(n["node_id"])

    totals: dict[str, float] = {}

    def _compute(nid: str) -> float:
        if nid in totals:
            return totals[nid]
        direct = float(leaf_values.get(nid, 0.0) or 0.0)
        child_sum = sum(_compute(cid) for cid in children_map.get(nid, []))
        val = round(direct + child_sum, 4)
        totals[nid] = val
        return val

    grand_total = round(sum(_compute(rid) for rid in roots), 4)
    return {
        "dim": clean_dim,
        "totals_by_node": totals,
        "grand_total": grand_total,
    }


def _collect_descendant_leaves(
    root_id: str,
    children_map: dict[str, list[str]],
) -> list[str]:
    leaves: list[str] = []
    stack = [root_id]
    seen: set[str] = set()
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        kids = children_map.get(cur, [])
        if not kids:
            leaves.append(cur)
        else:
            for k in reversed(kids):
                stack.append(k)
    return leaves


def disaggregate_top_down(
    conn: Any,
    dim: str,
    parent_node_id: str,
    target_total: float,
    *,
    mode: str = "weight",
    locked_values: dict[str, float] | None = None,
    custom_weights: dict[str, float] | None = None,
    precision: int = 2,
) -> dict[str, Any]:
    """自顶向下守恒分摊：将目标总量分摊至指定父节点的所有叶子子节点，支持锁定节点且严格守恒。"""
    clean_dim = _validate_dim(dim)
    total = float(target_total)
    if total < 0:
        raise ValueError("目标总量 target_total 不能为负数")
    if mode not in ("weight", "equal"):
        raise ValueError("分摊模式 mode 仅支持 weight 或 equal")
    nodes = list_hierarchy_nodes(conn, clean_dim)
    by_id = {n["node_id"]: n for n in nodes}
    if parent_node_id not in by_id:
        raise ValueError(f"父节点「{parent_node_id}」在维度「{clean_dim}」中不存在")

    children_map: dict[str, list[str]] = {}
    for n in nodes:
        pid = n["parent_id"]
        if pid and pid in by_id:
            children_map.setdefault(pid, []).append(n["node_id"])

    leaf_ids = _collect_descendant_leaves(parent_node_id, children_map)
    locked_map = locked_values or {}
    weights_map = custom_weights or {}

    locked_ids = [nid for nid in leaf_ids if nid in locked_map]
    unlocked_ids = [nid for nid in leaf_ids if nid not in locked_map]

    allocations: dict[str, float] = {}
    locked_sum = 0.0
    for nid in locked_ids:
        lv = float(locked_map[nid])
        if lv < 0:
            raise ValueError(f"锁定子节点「{nid}」数值不能为负数")
        allocations[nid] = round(lv, precision)
        locked_sum += allocations[nid]

    if locked_sum > total + 1e-6:
        raise ValueError(f"锁定子节点合计（{locked_sum:.2f}）超出目标总量（{total:.2f}），无法分摊")

    if not unlocked_ids:
        if abs(locked_sum - total) > 1e-6:
            raise ValueError("所有子节点均已锁定且合计不等于目标总量")
    else:
        remaining = max(0.0, total - locked_sum)
        eff_weights: dict[str, float] = {}
        for nid in unlocked_ids:
            if mode == "equal":
                eff_weights[nid] = 1.0
            else:
                w = float(weights_map.get(nid, by_id[nid]["weight"]))
                eff_weights[nid] = max(0.0, w)
        total_w = sum(eff_weights.values())
        if total_w <= 0:
            eff_weights = {nid: 1.0 for nid in unlocked_ids}
            total_w = float(len(unlocked_ids))

        for nid in unlocked_ids:
            allocations[nid] = round(remaining * (eff_weights[nid] / total_w), precision)

        # 精确守恒修正：将四舍五入尾差归入权重最大的未锁定叶子节点
        residual = round(total - sum(allocations.values()), precision)
        if abs(residual) > 0:
            anchor_id = max(unlocked_ids, key=lambda nid: eff_weights[nid])
            allocations[anchor_id] = round(allocations[anchor_id] + residual, precision)

    leaves_out = [
        {
            "node_id": nid,
            "node_name": by_id[nid]["node_name"],
            "weight": float(weights_map.get(nid, by_id[nid]["weight"])),
            "locked": nid in locked_map,
            "allocated_qty": allocations[nid],
        }
        for nid in leaf_ids
    ]
    return {
        "dim": clean_dim,
        "parent_node_id": parent_node_id,
        "mode": mode,
        "target_total": round(total, precision),
        "locked_sum": round(locked_sum, precision),
        "allocated_sum": round(sum(allocations.values()), precision),
        "leaves": leaves_out,
    }
