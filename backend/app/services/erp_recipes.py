"""Wave P4 可插拔 ERP / MES 连接器适配配方（金蝶云星空 / 用友 U8+ / SAP S/4HANA）。

提供标准化字段指纹映射、计量单位换算预设、入站预览转换与出站 Outbox Payload 渲染模板。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

_NUMERIC_CANONICAL_FIELDS = frozenset({
    "on_hand_qty",
    "qty",
    "plan_qty",
    "unit_cost",
    "unit_price",
    "shelf_life_days",
})

ERP_ADAPTER_RECIPES: dict[str, dict[str, Any]] = {
    "kingdee_k3cloud": {
        "recipe_id": "kingdee_k3cloud",
        "erp_name": "金蝶云星空 (K/3 Cloud)",
        "vendor": "Kingdee",
        "auth_mode": "WebAPI JSON + AppSecret / Session Cookie",
        "api_protocol": "REST/JSON",
        "default_endpoints": {
            "query": "/K3Cloud/Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.ExecuteBillQuery.common.kdsvc",
            "save": "/K3Cloud/Kingdee.BOS.WebApi.ServicesStub.DynamicFormService.Save.common.kdsvc",
        },
        "inbound_field_map": {
            "sku": {
                "FNumber": "sku_id",
                "FName": "sku_name",
                "FMaterialGroup.FName": "category",
                "FBaseUnitId.FName": "unit",
                "FExpPeriod": "shelf_life_days",
                "FRefCost": "unit_cost",
            },
            "inventory": {
                "FMaterialId.FNumber": "sku_id",
                "FStockId.FNumber": "warehouse_code",
                "FBaseQty": "on_hand_qty",
                "FLot.FNumber": "lot_no",
                "FExpiryDate": "expiry_date",
            },
            "sales_order": {
                "FBillNo": "order_id",
                "FMaterialId.FNumber": "sku_id",
                "FQty": "qty",
                "FDeliveryDate": "due_date",
                "FCustId.FName": "customer",
            },
            "work_order": {
                "FBillNo": "mo_id",
                "FMaterialId.FNumber": "sku_id",
                "FQty": "plan_qty",
                "FWorkShopID.FNumber": "factory_code",
                "FPlanFinishDate": "due_date",
            },
        },
        "uom_conversion_presets": [
            {"from_uom": "箱", "to_uom": "件", "factor": 24.0},
            {"from_uom": "吨", "to_uom": "kg", "factor": 1000.0},
            {"from_uom": "托", "to_uom": "箱", "factor": 50.0},
        ],
        "outbound_outbox_templates": {
            "mo_release": {
                "formid": "PRD_MO",
                "data": {
                    "Model": {
                        "FBillNo": "{mo_id}",
                        "FMaterialId": {"FNumber": "{sku_id}"},
                        "FQty": "{plan_qty}",
                        "FWorkShopID": {"FNumber": "{factory_code}"},
                        "FPlanFinishDate": "{due_date}",
                    }
                },
            },
            "pr_create": {
                "formid": "PUR_Requisition",
                "data": {
                    "Model": {
                        "FBillNo": "{pr_id}",
                        "FEntity": [
                            {
                                "FMaterialId": {"FNumber": "{material_id}"},
                                "FReqQty": "{order_qty}",
                                "FArrivalDate": "{need_by_date}",
                            }
                        ],
                    }
                },
            },
        },
    },
    "yonyou_u8": {
        "recipe_id": "yonyou_u8",
        "erp_name": "用友 U8+ / NC Cloud",
        "vendor": "Yonyou",
        "auth_mode": "OpenAPI OAuth2 Bearer Token",
        "api_protocol": "REST/JSON",
        "default_endpoints": {
            "token": "/api/system/token",
            "query": "/api/inventory/batch_get",
            "save": "/api/mom_order/add",
        },
        "inbound_field_map": {
            "sku": {
                "cInvCode": "sku_id",
                "cInvName": "sku_name",
                "cInvCName": "category",
                "cComUnitName": "unit",
                "iMassDate": "shelf_life_days",
                "iInvSPrice": "unit_price",
            },
            "inventory": {
                "cInvCode": "sku_id",
                "cWhCode": "warehouse_code",
                "iQuantity": "on_hand_qty",
                "cBatch": "lot_no",
                "dVDate": "expiry_date",
            },
            "sales_order": {
                "cSOCode": "order_id",
                "cInvCode": "sku_id",
                "iQuantity": "qty",
                "dPreDate": "due_date",
                "cCusName": "customer",
            },
            "work_order": {
                "MoCode": "mo_id",
                "InvCode": "sku_id",
                "Qty": "plan_qty",
                "MDeptCode": "factory_code",
                "DueDate": "due_date",
            },
        },
        "uom_conversion_presets": [
            {"from_uom": "箱", "to_uom": "件", "factor": 24.0},
            {"from_uom": "吨", "to_uom": "kg", "factor": 1000.0},
            {"from_uom": "托", "to_uom": "箱", "factor": 50.0},
        ],
        "outbound_outbox_templates": {
            "mo_release": {
                "api": "mom_order",
                "body": {
                    "MoCode": "{mo_id}",
                    "InvCode": "{sku_id}",
                    "Qty": "{plan_qty}",
                    "MDeptCode": "{factory_code}",
                    "DueDate": "{due_date}",
                },
            },
            "pr_create": {
                "api": "pu_appvouch",
                "body": {
                    "cCode": "{pr_id}",
                    "cInvCode": "{material_id}",
                    "fQuantity": "{order_qty}",
                    "dRequirDate": "{need_by_date}",
                },
            },
        },
    },
    "sap_s4hana": {
        "recipe_id": "sap_s4hana",
        "erp_name": "SAP S/4HANA",
        "vendor": "SAP",
        "auth_mode": "OData v4 / OAuth2 Client Credentials",
        "api_protocol": "OData/JSON",
        "default_endpoints": {
            "product": "/sap/opu/odata/sap/API_PRODUCT_SRV/A_Product",
            "production_order": "/sap/opu/odata/sap/API_PRODUCTION_ORDER_2_SRV/A_ProductionOrder_2",
            "purchase_req": "/sap/opu/odata/sap/API_PURCHASEREQ_PROCESS_SRV/A_PurchaseRequisitionHeader",
        },
        "inbound_field_map": {
            "sku": {
                "MATNR": "sku_id",
                "MAKTX": "sku_name",
                "MATKL": "category",
                "MEINS": "unit",
                "MHDHB": "shelf_life_days",
                "STPRS": "unit_cost",
            },
            "inventory": {
                "MATNR": "sku_id",
                "LGORT": "warehouse_code",
                "LABST": "on_hand_qty",
                "CHARG": "lot_no",
                "VFDAT": "expiry_date",
            },
            "sales_order": {
                "VBELN": "order_id",
                "MATNR": "sku_id",
                "KWMENG": "qty",
                "EDATU": "due_date",
                "KUNNR": "customer",
            },
            "work_order": {
                "AUFNR": "mo_id",
                "MATNR": "sku_id",
                "GAMNG": "plan_qty",
                "WERKS": "factory_code",
                "GLTRP": "due_date",
            },
        },
        "uom_conversion_presets": [
            {"from_uom": "KAR", "to_uom": "ST", "factor": 24.0},
            {"from_uom": "TO", "to_uom": "KG", "factor": 1000.0},
            {"from_uom": "PAL", "to_uom": "KAR", "factor": 50.0},
        ],
        "outbound_outbox_templates": {
            "mo_release": {
                "service": "API_PRODUCTION_ORDER_2_SRV",
                "payload": {
                    "ManufacturingOrder": "{mo_id}",
                    "Material": "{sku_id}",
                    "TotalQuantity": "{plan_qty}",
                    "ProductionPlant": "{factory_code}",
                    "MfgOrderPlannedEndDate": "{due_date}",
                },
            },
            "pr_create": {
                "service": "API_PURCHASEREQ_PROCESS_SRV",
                "payload": {
                    "PurchaseRequisition": "{pr_id}",
                    "Material": "{material_id}",
                    "RequestedQuantity": "{order_qty}",
                    "DeliveryDate": "{need_by_date}",
                },
            },
        },
    },
}


def list_erp_recipes() -> list[dict[str, Any]]:
    """返回所有预置 ERP/MES 适配配方摘要列表。"""
    items: list[dict[str, Any]] = []
    for r in ERP_ADAPTER_RECIPES.values():
        items.append({
            "recipe_id": r["recipe_id"],
            "erp_name": r["erp_name"],
            "vendor": r["vendor"],
            "auth_mode": r["auth_mode"],
            "api_protocol": r["api_protocol"],
            "entity_field_counts": {k: len(v) for k, v in r["inbound_field_map"].items()},
            "uom_preset_count": len(r["uom_conversion_presets"]),
            "outbox_event_types": list(r["outbound_outbox_templates"].keys()),
        })
    return items


def get_erp_recipe(recipe_id: str) -> dict[str, Any]:
    """返回指定 ERP/MES 适配配方完整定义。"""
    rid = (recipe_id or "").strip().lower()
    if rid not in ERP_ADAPTER_RECIPES:
        raise ValueError(f"未找到 ERP 适配配方「{recipe_id}」")
    return deepcopy(ERP_ADAPTER_RECIPES[rid])


def _coerce_field_value(field_name: str, value: Any) -> Any:
    if field_name not in _NUMERIC_CANONICAL_FIELDS or value is None or value == "":
        return value
    if isinstance(value, (int, float)):
        return int(value) if field_name == "shelf_life_days" else float(value)
    try:
        num = float(str(value).replace(",", "").strip())
        return int(num) if field_name == "shelf_life_days" else num
    except ValueError:
        return value


def preview_erp_record_mapping(
    recipe_id: str,
    entity_type: str,
    sample_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """按指定 ERP 配方把原始样例行预览映射为标准领域模型（Canonical Domain Model）。"""
    recipe = get_erp_recipe(recipe_id)
    etype = (entity_type or "").strip().lower()
    field_map: dict[str, str] | None = recipe["inbound_field_map"].get(etype)
    if field_map is None:
        valid = ", ".join(sorted(recipe["inbound_field_map"].keys()))
        raise ValueError(f"不支持的实体类型「{entity_type}」，可选：{valid}")

    mapped_rows: list[dict[str, Any]] = []
    matched_fields: set[str] = set()
    unmapped_fields: set[str] = set()
    seen_canonical: set[str] = set()

    for row in sample_rows:
        if not isinstance(row, dict):
            continue
        out: dict[str, Any] = {}
        for src_key, raw_val in row.items():
            if src_key in field_map:
                dst_key = field_map[src_key]
                out[dst_key] = _coerce_field_value(dst_key, raw_val)
                matched_fields.add(src_key)
                seen_canonical.add(dst_key)
            else:
                unmapped_fields.add(src_key)
        mapped_rows.append(out)

    all_canonical = set(field_map.values())
    missing_canonical = sorted(all_canonical - seen_canonical)
    return {
        "recipe_id": recipe["recipe_id"],
        "erp_name": recipe["erp_name"],
        "entity_type": etype,
        "input_row_count": len(sample_rows),
        "mapped_rows": mapped_rows,
        "matched_fields": sorted(matched_fields),
        "unmapped_source_fields": sorted(unmapped_fields),
        "missing_canonical_fields": missing_canonical,
    }


def _render_template_obj(obj: Any, values: dict[str, Any]) -> Any:
    if isinstance(obj, dict):
        return {k: _render_template_obj(v, values) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_render_template_obj(v, values) for v in obj]
    if isinstance(obj, str) and obj.startswith("{") and obj.endswith("}"):
        key = obj[1:-1]
        return values.get(key, obj)
    return obj


def render_outbox_payload(
    recipe_id: str,
    event_type: str,
    canonical_record: dict[str, Any],
) -> dict[str, Any]:
    """根据 ERP 配方渲染出站 Outbox 推单 JSON Payload。"""
    recipe = get_erp_recipe(recipe_id)
    tpl = recipe["outbound_outbox_templates"].get(event_type)
    if tpl is None:
        valid = ", ".join(sorted(recipe["outbound_outbox_templates"].keys()))
        raise ValueError(f"未找到出站模板「{event_type}」，可选：{valid}")
    return {
        "recipe_id": recipe["recipe_id"],
        "event_type": event_type,
        "payload": _render_template_obj(tpl, canonical_record),
    }
