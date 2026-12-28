"""统一主数据与核心领域仓储层。"""

from backend.app.db.repositories import (
    aps_schedule_repo,
    capacity_repo,
    demand_forecast_repo,
    enterprise_config_repo,
    inventory_repo,
    knowledge_rule_repo,
    master_repo,
    mfg_engineering_repo,
    platform_ops_repo,
    sku_repo,
    work_order_repo,
)

__all__ = [
    "aps_schedule_repo",
    "capacity_repo",
    "demand_forecast_repo",
    "enterprise_config_repo",
    "inventory_repo",
    "knowledge_rule_repo",
    "master_repo",
    "mfg_engineering_repo",
    "platform_ops_repo",
    "sku_repo",
    "work_order_repo",
]
