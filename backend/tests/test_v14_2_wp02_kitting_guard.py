"""WP-02 回归测试：KB-010 硬编码 '齐套' 清零（急单插队如实缺料 / 借料交集强校验 / 加班不污染主数据 / 替代料审计）。"""
from __future__ import annotations

from backend.app.db.connection import db_session


def test_wp02_urgent_insert_sku1009_reports_honest_shortage(isolated_app) -> None:
    """已知缺料 SKU-1009 急单插队必须如实返回 kitting_status='缺料' 并列出 M-009 / M-021。"""
    client, _ = isolated_app
    r = client.post(
        "/api/v1/aps/work-orders/manage",
        json={
            "sku_id": "SKU-1009",
            "line_code": "L4",
            "qty": 600,
            "due_date": "2026-12-16",
            "is_urgent_insert": True,
            "actor": "测试员",
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["kitting_status"] == "缺料", f"急单插队被误标齐套: {data}"
    miss_ids = {m["material_id"] for m in data.get("missing_materials") or []}
    assert {"M-009", "M-021"}.issubset(miss_ids), f"缺料清单不完整: {miss_ids}"
    mo_id = data["mo_id"]
    with db_session() as conn:
        row = conn.execute(
            "SELECT kitting_status, shortage_detail FROM work_orders WHERE mo_id = ?", (mo_id,)
        ).fetchone()
        assert row is not None
        assert row["kitting_status"] == "缺料"
        assert "M-009" in row["shortage_detail"] and "M-021" in row["shortage_detail"]
        iv = conn.execute(
            "SELECT replenish_warning FROM aps_wo_interventions WHERE mo_id = ?", (mo_id,)
        ).fetchone()
        assert iv is not None and "催料" in str(iv["replenish_warning"] or "")


def test_wp02_borrow_shared_material_rejects_disjoint_materials(isolated_app) -> None:
    """饮料工单（无共同物料）向坚果缺料工单借料必须返回 HTTP 422。"""
    client, _ = isolated_app
    # MO-2612-013 = SKU-1009 坚果礼盒（缺 M-009/M-021）；MO-2612-008 = SKU-1007 饮料工单
    with db_session() as conn:
        donor = conn.execute(
            "SELECT mo_id, sku_id FROM work_orders WHERE mo_id = 'MO-2612-008'"
        ).fetchone()
        assert donor is not None and str(donor["sku_id"]).startswith("SKU-1007")
    r = client.post(
        "/api/v1/aps/work-orders/MO-2612-013/intervene",
        json={
            "action": "borrow_shared_material",
            "donor_mo_id": "MO-2612-008",
            "factory": "all",
            "actor": "测试员",
        },
    )
    assert r.status_code == 422, f"无共同物料借料未被拦截: {r.status_code} {r.text}"
    assert "无共同物料" in r.text


def test_wp02_borrow_shared_material_updates_both_sides(isolated_app) -> None:
    """共享 M-021 的礼盒工单借料：目标与借出方齐套态均须重新核算并写入待补采提醒。"""
    client, _ = isolated_app
    with db_session() as conn:
        drow = conn.execute(
            "SELECT mo_id FROM work_orders WHERE is_frozen = 0 AND sku_id = 'SKU-1002' ORDER BY mo_id LIMIT 1"
        ).fetchone()
        assert drow is not None
        donor_id = str(drow["mo_id"])
    r = client.post(
        "/api/v1/aps/work-orders/MO-2612-013/intervene",
        json={
            "action": "borrow_shared_material",
            "donor_mo_id": donor_id,
            "factory": "all",
            "actor": "测试员",
        },
    )
    assert r.status_code == 200, r.text
    with db_session() as conn:
        tgt = conn.execute("SELECT kitting_status, shortage_detail FROM work_orders WHERE mo_id = 'MO-2612-013'").fetchone()
        don = conn.execute("SELECT kitting_status FROM work_orders WHERE mo_id = ?", (donor_id,)).fetchone()
        assert tgt["kitting_status"] == "缺料"  # 仅借到共享料，M-009 仍缺，必须诚实保持缺料
        assert "M-009" in tgt["shortage_detail"]
        assert don["kitting_status"] in ("齐套", "缺料")
        iv = conn.execute("SELECT replenish_warning FROM aps_wo_interventions WHERE mo_id = ?", (donor_id,)).fetchone()
        assert iv is not None and "待补采" in str(iv["replenish_warning"] or "")


def test_wp02_overtime_does_not_mutate_production_lines_weekly_hours(isolated_app) -> None:
    """加班干预只写 line_daily_calendar 当日临时加班，绝不修改 production_lines.weekly_hours 主数据。"""
    client, _ = isolated_app
    with db_session() as conn:
        wo = conn.execute(
            "SELECT mo_id, line_code FROM work_orders WHERE is_frozen = 0 AND kitting_status = '齐套' ORDER BY mo_id LIMIT 1"
        ).fetchone()
        assert wo is not None
        mo_id = str(wo["mo_id"])
        lc = str(wo["line_code"])
        before_wh = float(
            conn.execute("SELECT weekly_hours FROM production_lines WHERE line_code = ?", (lc,)).fetchone()["weekly_hours"]
        )
        before_ot = float(
            conn.execute(
                "SELECT COALESCE(SUM(overtime_hours), 0) AS s FROM line_daily_calendar WHERE line_code = ?", (lc,)
            ).fetchone()["s"]
        )
    r = client.post(
        f"/api/v1/aps/work-orders/{mo_id}/intervene",
        json={"action": "split_or_overtime", "split_qty": 0, "overtime_hours": 4, "factory": "all", "actor": "测试员"},
    )
    assert r.status_code == 200, r.text
    with db_session() as conn:
        after_wh = float(
            conn.execute("SELECT weekly_hours FROM production_lines WHERE line_code = ?", (lc,)).fetchone()["weekly_hours"]
        )
        after_ot = float(
            conn.execute(
                "SELECT COALESCE(SUM(overtime_hours), 0) AS s FROM line_daily_calendar WHERE line_code = ?", (lc,)
            ).fetchone()["s"]
        )
        assert after_wh == before_wh, f"主数据 weekly_hours 被污染: {before_wh} -> {after_wh}"
        assert abs((after_ot - before_ot) - 4.0) < 0.05, f"当日日历加班未增加 4h: {before_ot} -> {after_ot}"


def test_wp02_alt_bom_apply_writes_valid_audit_log(isolated_app) -> None:
    """替代料应用校验库存充足且同单无其他缺料，并写入 1 条有效 audit_logs（列名正确、0 异常被吞）。"""
    client, _ = isolated_app
    with db_session() as conn:
        before_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"])
    r = client.post(
        "/api/v1/aps/alt-bom/apply",
        json={"mo_id": "MO-2612-006", "primary_material_id": "M-003", "alt_material_id": "M-003-ALT", "actor": "测试员"},
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["unlocked"] is True
    assert data["kitting_status"] == "齐套"
    with db_session() as conn:
        after_cnt = int(conn.execute("SELECT COUNT(*) AS c FROM audit_logs").fetchone()["c"])
        assert after_cnt == before_cnt + 1
        last = conn.execute(
            "SELECT actor, action_type, target_obj, approval_status FROM audit_logs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert last["target_obj"] == "MO-2612-006"
        assert last["actor"] == "admin(管理层)"  # P0 #074: 服务端强制注入验签身份，忽略请求体伪造 actor
        assert "替代料" in str(last["action_type"])
        wo = conn.execute("SELECT kitting_status, shortage_detail FROM work_orders WHERE mo_id = 'MO-2612-006'").fetchone()
        assert wo["kitting_status"] == "齐套" and wo["shortage_detail"] == ""