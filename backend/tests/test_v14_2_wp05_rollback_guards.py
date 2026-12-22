"""WP-05 Phase 0 整改行为测试：快照真回滚、单 SKU 共识护栏、冻结版本写拦截。

覆盖：
a) 修改 SKU-1001 模型后快照回滚，8 周预测总额精确恢复；
b) 修改 SKU-1027 @ WH-CD 安全库存 394→600 后回滚快照，WH-CD 精确恢复 394；
c) 单 SKU 编辑冻结周 / 超 ±30% 未确认返回 422（服务层抛 ValueError，路由层映射）；
d) 冻结版本写入被拦截（PlanVersionLockedError，路由层映射 423/422）。
"""

from __future__ import annotations

import pytest

from backend.app.db.connection import db_session
from backend.app.services import consensus, forecasting, plan_versions, snapshots


def _sku_baseline_total(conn, sku_id: str, weeks: int = 8) -> float:
    rows = conn.execute(
        "SELECT week_start, baseline_qty FROM forecast_baseline WHERE sku_id = ? AND version = 'v1.0' ORDER BY week_start",
        (sku_id,),
    ).fetchall()
    return round(sum(float(r["baseline_qty"] or 0.0) for r in rows[:weeks]), 1)


def _sku_current_total(conn, sku_id: str, weeks: int = 8) -> float:
    rows = forecasting.get_three_layer_weekly_rows(conn, version="v1.0", sku_id=sku_id)
    rows = sorted(rows, key=lambda r: str(r["week_start"]))
    return round(sum(float(r["current_qty"] or 0.0) for r in rows[:weeks]), 1)


def test_a_sku1001_model_snapshot_rollback_restores_baseline(isolated_app):
    """改模型 → 快照回滚，8 周基线与共识总额逐箱还原（使用隔离库避免前序用例改写全局默认模型）。"""
    _client, _ = isolated_app
    with db_session() as conn:
        pre_base = _sku_baseline_total(conn, "SKU-1001")
        pre_cur = _sku_current_total(conn, "SKU-1001")

        snap_id = snapshots.create_snapshot(
            conn,
            domain="demand",
            action_label="WP-05-A 单SKU模型修改",
            target_ref="SKU-1001",
            actor="wp05-test",
        )

        consensus.update_forecast_config(
            conn,
            sku_id="SKU-1001",
            forced_model="Holt-Winters",
            reason="WP-05-A 回滚验证",
            actor="wp05-test",
        )
        mid_base = _sku_baseline_total(conn, "SKU-1001")
        assert mid_base != pre_base, "模型修改后基线应发生变化"

        snapshots.rollback_snapshot(conn, snapshot_id=snap_id, actor="wp05-test")

        post_base = _sku_baseline_total(conn, "SKU-1001")
        post_cur = _sku_current_total(conn, "SKU-1001")
        assert post_base == pre_base, f"基线未精确还原：{post_base} != {pre_base}"
        assert post_cur == pytest.approx(pre_cur, abs=0.1), f"共识总额未精确还原：{post_cur} != {pre_cur}"
        # 种子数据 SKU-1001 未来 8 周共识总额应落在合理量级（生产库种子约 26,448 箱；隔离测试库种子略有尾差）
        assert 20000.0 <= post_cur <= 30000.0, f"共识总额量级异常：{post_cur}"


def test_b_sku1027_whcd_safety_stock_rollback():
    """安全库存 394→600 后快照回滚，WH-CD 精确恢复 394。"""
    with db_session() as conn:
        pre = conn.execute(
            "SELECT safety_stock FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
            ("SKU-1027", "WH-CD"),
        ).fetchone()
        assert pre is not None
        pre_qty = float(pre["safety_stock"])
        assert pre_qty == pytest.approx(394.0, abs=0.1)

        snap_id = snapshots.create_snapshot(
            conn,
            domain="sop_inventory",
            action_label="WP-05-B 安全库存修改",
            target_ref="SKU-1027@WH-CD",
            actor="wp05-test",
        )

        conn.execute(
            "UPDATE warehouse_sku_stock SET safety_stock = ? WHERE sku_id = ? AND warehouse_code = ?",
            (600.0, "SKU-1027", "WH-CD"),
        )
        mid = float(conn.execute(
            "SELECT safety_stock FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
            ("SKU-1027", "WH-CD"),
        ).fetchone()["safety_stock"])
        assert mid == pytest.approx(600.0, abs=0.1)

        snapshots.rollback_snapshot(conn, snapshot_id=snap_id, actor="wp05-test")

        post = float(conn.execute(
            "SELECT safety_stock FROM warehouse_sku_stock WHERE sku_id = ? AND warehouse_code = ?",
            ("SKU-1027", "WH-CD"),
        ).fetchone()["safety_stock"])
        assert post == pytest.approx(pre_qty, abs=0.1), f"安全库存未精确还原：{post} != {pre_qty}"
        assert post == pytest.approx(394.0, abs=0.1)


def test_c_single_sku_frozen_week_without_confirm_rejected():
    """单 SKU 编辑冻结周未二次确认 → ValueError（路由映射 422）。"""
    with db_session() as conn:
        board = consensus.get_consensus_board(conn, version="v1.0", horizon_weeks=12)
        weeks = list(board.get("weeks") or [])
        assert weeks, "种子数据应包含预测周"
        frozen = weeks[:2]

        with pytest.raises(ValueError, match="冻结期保护"):
            consensus.upsert_consensus(
                conn,
                version="v1.0",
                week_start=frozen[0],
                consensus_qty=5000.0,
                actor="wp05-test",
                sku_id="SKU-1001",
                reason_code="PROMO",
                reason_text="WP-05-C 冻结周未确认",
                confirm_freeze=False,
                confirm_threshold=True,
            )


def test_c_single_sku_threshold_exceeded_without_confirm_rejected():
    """单 SKU 调整超 ±30% 未确认业务依据 → ValueError（路由映射 422）。"""
    with db_session() as conn:
        board = consensus.get_consensus_board(conn, version="v1.0", horizon_weeks=12)
        weeks = list(board.get("weeks") or [])
        non_frozen = weeks[2]

        with pytest.raises(ValueError, match="大幅越界保护"):
            consensus.upsert_consensus(
                conn,
                version="v1.0",
                week_start=non_frozen,
                consensus_qty=999999.0,
                actor="wp05-test",
                sku_id="SKU-1001",
                reason_code="OTHER",
                reason_text="WP-05-C 越界未确认",
                confirm_freeze=True,
                confirm_threshold=False,
            )


def test_d_frozen_version_write_intercepted():
    """冻结版本在写入口被 PlanVersionLockedError 拦截（路由映射 423/422）。"""
    with db_session() as conn:
        pub = plan_versions.publish_version(
            conn,
            domain="demand",
            version_tag="WP-05-FROZEN",
            freeze=True,
            notes="WP-05-D 冻结拦截验证",
            actor="wp05-test",
        )
        try:
            with pytest.raises(plan_versions.PlanVersionLockedError, match="已冻结锁定"):
                plan_versions.ensure_version_writable(conn, domain="demand")
            with pytest.raises(plan_versions.PlanVersionLockedError, match="已冻结锁定"):
                plan_versions.ensure_version_writable(conn, version_id=pub["version_id"])
        finally:
            conn.execute("DELETE FROM plan_versions WHERE version_id = ?", (pub["version_id"],))


def test_e_frozen_version_blocks_http_work_order_and_consensus(isolated_app):
    """路由层 DoD：冻结 aps/demand 计划版本后，改单与改共识接口返回 422/423 拦截。"""
    client, _ = isolated_app
    r_aps_pub = client.post(
        "/api/v1/versions/publish",
        json={"domain": "aps", "version_tag": "WP-05-APS-FROZEN", "freeze": True},
    )
    assert r_aps_pub.status_code == 200, r_aps_pub.text
    r_wo = client.post(
        "/api/v1/aps/work-orders/manage",
        json={"sku_id": "SKU-1002", "line_code": "L1", "qty": 100, "due_date": "2026-12-20"},
    )
    assert r_wo.status_code in (422, 423), f"冻结 aps 版本后改单未被拦截: {r_wo.status_code} {r_wo.text}"

    r_dem_pub = client.post(
        "/api/v1/versions/publish",
        json={"domain": "demand", "version_tag": "WP-05-DEMAND-FROZEN", "freeze": True},
    )
    assert r_dem_pub.status_code == 200, r_dem_pub.text
    r_cons = client.put(
        "/api/v1/demand/consensus",
        json={"version": "v1.0", "week_start": "2026-12-07", "consensus_qty": 100},
    )
    assert r_cons.status_code in (422, 423), f"冻结 demand 版本后改共识未被拦截: {r_cons.status_code} {r_cons.text}"


def test_f_update_forecast_config_snapshot_rollback_via_returned_snapshot(isolated_app):
    """模型重算接口返回的快照必须可一键精确回滚，锁住基线只读底线。"""
    _client, _ = isolated_app
    with db_session() as conn:
        pre_base = _sku_baseline_total(conn, "SKU-1001")
        pre_cur = _sku_current_total(conn, "SKU-1001")
        res = consensus.update_forecast_config(
            conn,
            sku_id="SKU-1001",
            forced_model="Holt-Winters",
            reason="WP-05-F 模型重算回滚验证",
            actor="wp05-test",
        )
        snap_id = str(res["snapshot_id"])
        assert snap_id
        mid = _sku_baseline_total(conn, "SKU-1001")
        assert mid != pre_base, "模型重算后基线应发生变化"

        snapshots.rollback_snapshot(conn, snapshot_id=snap_id, actor="wp05-test")

        post_base = _sku_baseline_total(conn, "SKU-1001")
        post_cur = _sku_current_total(conn, "SKU-1001")
        assert post_base == pytest.approx(pre_base, abs=0.1), f"模型重算快照未还原基线：{post_base} != {pre_base}"
        assert post_cur == pytest.approx(pre_cur, abs=0.1), f"模型重算快照未还原共识：{post_cur} != {pre_cur}"


def test_g_single_sku_manual_adj_independent_from_activity_and_group_all(isolated_app):
    """单 SKU 人工调整必须独立计入 manual_adj_qty，不得揉进 activity_qty，且集团 ALL 汇总行同步体现。"""
    _client, _ = isolated_app
    with db_session() as conn:
        board_before = consensus.get_consensus_board(conn, version="v1.0", horizon_weeks=12)
        weeks = list(board_before.get("weeks") or [])
        assert len(weeks) >= 3
        target_ws = weeks[2]
        row_before = next(m for m in board_before["matrix"] if m["week_start"] == target_ws)
        sku_before = next(
            r
            for r in forecasting.get_three_layer_weekly_rows(conn, version="v1.0", sku_id="SKU-1001")
            if str(r["week_start"]) == target_ws
        )
        auto_qty = round(float(sku_before["current_qty"] or 0.0), 1)
        event_before = round(float(sku_before["event_qty"] or 0.0), 1)
        delta = 120.0
        new_qty = round(auto_qty + delta, 1)

        consensus.upsert_consensus(
            conn,
            version="v1.0",
            week_start=target_ws,
            consensus_qty=new_qty,
            actor="wp05-test",
            sku_id="SKU-1001",
            reason_code="OTHER",
            reason_text="WP-05-G 单SKU人工调整独立成行验证",
            confirm_freeze=True,
            confirm_threshold=True,
        )

        sku_after = next(
            r
            for r in forecasting.get_three_layer_weekly_rows(conn, version="v1.0", sku_id="SKU-1001")
            if str(r["week_start"]) == target_ws
        )
        assert round(float(sku_after["event_qty"] or 0.0), 1) == event_before, "人工调整被揉进 event_qty(活动增量)"
        assert float(sku_after["manual_adj_qty"] or 0.0) == pytest.approx(delta, abs=0.2)
        assert float(sku_after["current_qty"] or 0.0) == pytest.approx(new_qty, abs=0.2)

        board_after = consensus.get_consensus_board(conn, version="v1.0", horizon_weeks=12)
        row_after = next(m for m in board_after["matrix"] if m["week_start"] == target_ws)
        assert float(row_after["activity_qty"]) == pytest.approx(float(row_before["activity_qty"]), abs=0.1), (
            "单 SKU 人工调整错误改变了集团 activity_qty"
        )
        assert float(row_after["manual_adj_qty"]) == pytest.approx(
            float(row_before["manual_adj_qty"]) + delta, abs=0.5
        )
        assert float(row_after["consensus_qty"]) == pytest.approx(
            float(row_before["consensus_qty"]) + delta, abs=0.5
        )
        assert round(
            float(row_after["baseline_qty"])
            + float(row_after["seasonal_qty"])
            + float(row_after["activity_qty"])
            + float(row_after["manual_adj_qty"])
            - float(row_after["pullforward_qty"]),
            1,
        ) == round(float(row_after["consensus_qty"]), 1)
        all_row = conn.execute(
            "SELECT manual_adj_qty, consensus_qty FROM sop_consensus WHERE version = ? AND week_start = ? AND sku_id = 'ALL'",
            ("v1.0", target_ws),
        ).fetchone()
        assert all_row is not None
        assert float(all_row["manual_adj_qty"]) >= delta - 0.5
        assert float(all_row["consensus_qty"]) == pytest.approx(float(row_after["consensus_qty"]), abs=0.5)
