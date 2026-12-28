export interface ApsEnterpriseConstraintsProps {
  open: boolean;
  onClose: () => void;
  factory: string;
  onMutated?: () => void;
}

export type TabKey = 'mttr' | 'wip' | 'stability' | 'secondary' | 'bom' | 'buffers' | 'qms' | 'subcontract';

export interface MttrOutOfStockPart {
  part_name: string;
  lead_time_hours: number;
}

export interface MttrProfile {
  sample_count?: number;
  p50_hours?: number;
  p80_hours?: number;
  avg_mwt_hours?: number;
  spare_in_stock?: boolean;
  out_of_stock_parts?: MttrOutOfStockPart[];
  recommended_default_hours?: number;
}

export interface DowntimeRecord {
  id: number;
  line_code: string;
  start_date: string;
  down_type: string;
  confirm_stage: string;
  impact_h: number;
  reason?: string;
}

export interface EnterpriseWorkOrder {
  mo_id: string;
  line_code: string;
  sku_name: string;
  plan_qty?: number;
  completed_qty?: number;
  wip_status?: string;
}

export interface StabilityLockItem {
  factory_code: string;
  line_code: string;
  locked_until: string;
  reason?: string;
  actor?: string;
}

export interface SecondaryResourceItem {
  resource_id: string;
  resource_name: string;
  resource_type: string;
  capacity: number;
  unit: string;
  peak_demand?: number;
  is_conflict?: boolean;
}

export interface BomPrecedenceRule {
  id: number;
  semi_sku_id: string;
  fg_sku_id: string;
  min_lag_hours: number;
  max_lag_hours: number;
  transfer_batch_ratio?: number;
}

export interface StorageBufferItem {
  buffer_id: string;
  buffer_name: string;
  categories?: string[];
  peak_utilization_pct?: number;
  peak_occupied_cases?: number;
  max_capacity_cases?: number;
  peak_day?: string;
  is_overflow?: boolean;
}

export interface QmsHoldItem {
  hold_id: string;
  batch_no: string;
  item_code: string;
  item_name: string;
  quarantine_qty: number;
  unit: string;
  status: string;
  reason?: string;
}

export interface ReplenishOrderItem {
  replenish_mo_id: string;
  replenish_qty: number;
}

export interface SubcontractVendorItem {
  vendor_code: string;
  vendor_name: string;
  capability_tags?: string;
  daily_capacity_cases: number;
  truck_cutoff_hour: number;
  transit_lead_days: number;
  booked_qty?: number;
  utilization_pct?: number;
}

export interface SubcontractOrderItem {
  sub_mo_id: string;
  vendor_code: string;
  sku_name: string;
  qty: number;
  effective_dispatch_date: string;
  cutoff_met?: boolean;
  expected_return_date: string;
}

export interface EnterpriseConstraintsResponse {
  downtimes?: DowntimeRecord[];
  work_orders?: EnterpriseWorkOrder[];
  mttr_profiles?: Record<string, MttrProfile>;
  snapshot?: {
    secondary_resources?: {
      total_resources?: number;
      conflict_count?: number;
      resources?: SecondaryResourceItem[];
    };
    bom_stage_precedence?: {
      rule_count?: number;
      total_transfer_batch_saved_hours?: number;
      rules?: BomPrecedenceRule[];
    };
    storage_buffers?: {
      total_buffers?: number;
      overflow_buffer_count?: number;
      buffers?: StorageBufferItem[];
    };
    stability_lock?: {
      active?: boolean;
      recommended_cooldown_hours?: number;
      active_locks?: StabilityLockItem[];
    };
    qms_and_scrap?: {
      active_hold_count?: number;
      holds?: QmsHoldItem[];
      replenish_orders?: ReplenishOrderItem[];
    };
    subcontracting?: {
      vendor_count?: number;
      cutoff_missed_count?: number;
      vendors?: SubcontractVendorItem[];
      orders?: SubcontractOrderItem[];
    };
    maturity_score_summary?: {
      baseline_v12_8_pct?: number;
      current_v13_1_pct?: number;
    };
  };
}

export function getErrMsg(err: unknown): string {
  return err instanceof Error ? err.message : '未知错误';
}
