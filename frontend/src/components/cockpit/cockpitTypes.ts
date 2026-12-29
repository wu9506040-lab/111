export interface SeasonAnchor {
  tag: string;
  short: string;
  tone: 'peak' | 'trough';
  reason: string;
}

export interface BalancePoint {
  week: string;
  label: string;
  phase: 'history' | 'forecast';
  actual_sales: number | null;
  actual_output: number | null;
  actual_output_source?: string;
  planned_output: number | null;
  aps_scheduled_output?: number | null;
  prebuild_in_qty?: number | null;
  prebuild_use_qty?: number | null;
  prebuild_buffer_qty?: number | null;
  effective_supply_qty?: number | null;
  net_gap_after_prebuild?: number | null;
  alt_line_resolved_qty?: number | null;
  net_gap_after_balance?: number | null;
  alt_line_transfers?: Array<{ from_line: string; to_line: string; to_line_name: string; qty: number; hours: number; process_code: string }>;
  forecast_need: number | null;
  baseline_need?: number | null;
  p10: number | null;
  p90: number | null;
  effective_capacity: number | null;
  design_capacity: number | null;
  gap: number | null;
  bottleneck_gap?: number | null;
  plan_source?: 'history' | 'aps' | 'rccp';
  demand_hours?: number | null;
  available_hours?: number | null;
  bottleneck_load_pct?: number | null;
  bottleneck_line?: string;
  mix_cases_per_hour?: number | null;
  season_anchor?: SeasonAnchor | null;
  yoy_shift_note?: string;
}

export interface AlertResolution {
  alert_id: string;
  playbook_type: string;
  title: string;
  resolved_at: string;
  receipt_text: string;
}

export interface AlertItem {
  id: string;
  category: string;
  level: string;
  title: string;
  detail: string;
  impact_profit: number;
  impact_cash: number;
  impact_text: string;
  scenario: string;
  playbook_type?: string;
  focus_week?: string;
  target_route?: string;
  target_query?: string;
  sub_items?: { sku_id: string; sku_name: string; on_hand: number; life_usage_pct: number; status: string; capital: number }[];
  playbook_params?: Record<string, unknown>;
}

export interface CockpitV3 {
  version: string;
  aps_version: string;
  mode: string;
  factory: string;
  category?: string;
  window_meta?: {
    total_weeks: number;
    history_weeks: number;
    future_weeks: number;
    anchor_week: string;
  };
  kpis: {
    forecast_12w_total: number;
    forecast_12w_weeks: number;
    backtest_wape_pct: number;
    aps_otd_pct: number;
    aps_load_pct: number;
    aps_total_jobs: number;
    aps_on_time_jobs: number;
    aps_late_jobs: number;
    aps_scheduled_hours: number;
    aps_available_hours: number;
    shortage_work_orders: number;
    low_inventory_skus: number;
    shortage_materials: number;
    inventory_coverage_days: number;
    gross_profit_8w: number;
    revenue_8w: number;
    gross_margin_pct: number;
    target_profit_8w: number;
    target_revenue_8w: number;
    target_achieve_pct: number;
    kitting_rate_pct?: number;
    bottleneck_line_code?: string;
    bottleneck_line_name?: string;
    bottleneck_load_pct?: number;
    aps_setup_cip_hours?: number;
    line_load_bars?: { line_code: string; line_name: string; load_pct: number; shortage_jobs?: number; risk_jobs?: number }[];
    revenue_locked: number;
    revenue_forecast: number;
    locked_pct: number;
    fill_rate_pct: number;
    fill_target_pct: number;
    material_gap_orders: number;
    material_gap_units: number;
    capacity_gap_units: number;
    net_gap_after_prebuild?: number;
    prebuild_resolved_units?: number;
    alt_line_resolved_units?: number;
    net_gap_after_balance?: number;
    balance_waterfall?: {
      enabled: boolean;
      allow_cross_factory?: boolean;
      total_raw_gap: number;
      total_prebuild_resolved: number;
      total_alt_line_resolved: number;
      net_gap_after_balance: number;
      top_transfers: Array<{
        from_line: string;
        to_line: string;
        to_line_name: string;
        process_code: string;
        same_factory: boolean;
        total_qty: number;
        total_hours: number;
        sku_count: number;
      }>;
    };
    kitting_reconciliation?: {
      gross_shortage_materials?: number;
      in_transit_covered_materials?: number;
      net_true_shortage_materials?: number;
      qms_hold_blocked_mos?: number;
      bom_blocked_mos?: number;
      aps_blocked_mos?: number;
      one_line_summary?: string;
    };
    kitting_truth_summary?: {
      in_transit_covered_count?: number;
      true_shortage_count?: number;
      qms_blocked_mo_count?: number;
      scheduled_kitted_eta_conflict_count?: number;
      fefo_enabled?: boolean;
    };
    inventory_total_qty: number;
    inventory_on_hand_qty: number;
    inventory_transit_qty: number;
    inventory_slow_qty: number;
    inventory_slow_value: number;
    near_expiry_value?: number;
    inventory_value: number;
    inventory_dos_days: number;
    inventory_split: { normal_pct: number; transit_pct: number; slow_pct: number };
    wape_4w: number;
    backtest_accuracy_pct: number;
    bias_4w: number;
    bias_state: string;
    avg_price: number;
    avg_cost: number;
    avg_margin_per_unit: number;
    future8_weeks: number;
    fill_breakdown?: { key: string; label: string; count: number; qty: number; mo_ids?: string[] }[];
    aps_fill_total_jobs?: number;
    aps_fill_late_jobs?: number;
    aps_fill_overflow_jobs?: number;
    aps_fill_shortage_jobs?: number;
    aps_fill_other_jobs?: number;
    aps_14d_on_time_revenue?: number;
    aps_14d_total_revenue?: number;
    low_inventory_sku_wh_pairs?: number;
  };
  balance_trend: BalancePoint[];
  balance_waterfall?: {
    enabled: boolean;
    allow_cross_factory?: boolean;
    total_raw_gap: number;
    total_prebuild_resolved: number;
    total_alt_line_resolved: number;
    net_gap_after_balance: number;
    top_transfers: Array<{
      from_line: string;
      to_line: string;
      to_line_name: string;
      process_code: string;
      same_factory: boolean;
      total_qty: number;
      total_hours: number;
      sku_count: number;
    }>;
  };
  scoped_warehouses?: Array<{ warehouse_code: string; warehouse_name: string; region: string; role: string }>;
  capacity_standard_hours?: {
    model: string;
    formula: string;
    weeks: { week: string; demand_qty: number; demand_hours: number; available_hours: number; effective_capacity_cases: number; design_capacity_cases: number; planned_output_cases: number; bottleneck_gap_cases: number; load_pct: number; bottleneck_line: string; mix_cases_per_hour: number }[];
  };
  inventory_trend: {
    week: string;
    label: string;
    phase: string;
    inventory: number | null;
    safety_stock: number | null;
    ss_red_min?: number | null;
    ss_yellow_trigger?: number | null;
    ss_green_max?: number | null;
    ddmrp_zone?: 'red' | 'yellow' | 'green';
    network_dos_days?: number | null;
    bottleneck_wh_dos_days?: number | null;
    bottleneck_wh_code?: string;
    bottleneck_wh_name?: string;
    target_dos_days?: number | null;
    prebuild_in_qty?: number | null;
    prebuild_use_qty?: number | null;
    prebuild_buffer_qty?: number | null;
  }[];
  events: {
    kind: string;
    week: string;
    label: string;
    forecast_need: number;
    effective_capacity: number;
    planned_output: number;
    gap: number;
    delta_pct: number;
    reason: string;
    recommendation: string;
    scenario: string;
  }[];
  alerts: AlertItem[];
  resolved_alerts?: (AlertItem & { resolution: AlertResolution })[];
  alert_summary?: { active: number; resolved: number; total: number };
  range_summary?: {
    active: boolean;
    empty: boolean;
    start?: string;
    end?: string;
    total_weeks?: number;
    history_weeks?: number;
    future_weeks?: number;
    forecast_need_total?: number;
    actual_sales_total?: number;
    supply_gap_total?: number;
    message?: string;
  };
  resource_insights: {
    stockout_top: { sku_id: string; sku_name: string; status?: string; coverage_days: number; gap_days: number; weekly_demand: number; on_hand?: number; in_transit?: number; safety_stock?: number; suggested_replenish_qty?: number; reason?: string; risk_sales_yuan?: number }[];
    overstock_top: { sku_id: string; sku_name: string; on_hand: number; life_usage_pct: number; status: string; capital: number }[];
    bottleneck_line: { line_name: string; load_pct: number; scheduled_hours: number; available_hours: number } | null;
    scarce_material: { material_name: string; gap_qty: number; unit: string; lead_time_days: number } | null;
  };
  category_mix: { category: string; qty: number; share_pct: number }[];
  filter_meta: {
    categories: string[];
    factories: { factory_code: string; factory_name: string }[];
    updated_at: string;
  };
}

export type Metric = 'qty' | 'amount';
export type ChartView = 'balance' | 'inventory';
export type RollingWindow = 6 | 8 | 12 | 17 | 24 | 34 | 52 | 64 | 104;

export const COCKPIT_WINDOW_LABEL: Record<RollingWindow, string> = {
  6: '未来 1 个月',
  8: '未来 2 个月',
  12: '近3个月（4周实绩+8周计划）',
  17: '未来 4 个月',
  24: '未来 6 个月',
  34: '未来 8 个月',
  52: '未来 12 个月',
  64: '未来一年',
  104: '近2年（历史1年+预测1年）',
};

export interface ChartPoint extends BalancePoint {
  axis: string;
  band: [number, number] | null;
  sim_forecast_need?: number | null;
  sim_effective_capacity?: number | null;
  bucketWeeks?: number;
  isPartial?: boolean;
}
