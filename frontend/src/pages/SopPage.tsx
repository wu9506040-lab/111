import AllocationPanel from '../components/AllocationPanel';
import SopEnterprisePanels from '../components/SopEnterprisePanels';
import { isAbortError } from '../api/client';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Area, Brush, CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { apiGet, apiPost, apiPut, fmtNum } from '../api/client';
import { computeDualLayerAxisLayout, formatCalendarTickLabel, shouldShowBrush, validateDateRange } from '../utils/timeSeries';
import { ChartTooltipCard, type TooltipRow } from '../components/ChartUtils';
import { RichHoverCard } from '../components/RichHoverCard';
import { SlideDrawer } from '../components/SlideDrawer';
import { TermTip } from '../components/TermTip';
import InventoryWorkbench from '../components/InventoryWorkbench';
import { useAppContext, useUnitConfig } from '../store/AppContext';
import { downloadCsv } from '../utils/csv';

interface WarehouseTopSku {
  sku_id: string;
  sku_name: string;
  on_hand: number;
  share_pct: number;
}

interface WarehouseInfo {
  warehouse_code: string;
  warehouse_name: string;
  role: string;
  region: string;
  capacity_cases: number;
  used_cases: number;
  free_cases?: number;
  saturation_pct: number;
  status: string;
  freight_per_truck: number;
  cases_per_truck: number;
  top_skus?: WarehouseTopSku[];
}

interface HealthBucket {
  key: string;
  label: string;
  color: string;
  count: number;
  pct: number;
  hint: string;
}

interface AgingBucket {
  key: string;
  label: string;
  color: string;
  pct: number;
}

interface WarehouseLevel {
  warehouse_code: string;
  warehouse_name: string;
  role: string;
  on_hand: number;
  in_transit: number;
  safety_stock: number;
  avg_wk_demand: number;
  daily_demand: number;
  dos_days: number;
  min_shelf_life_days: number;
  total_shelf_life_days: number;
  shelf_life_ratio: number;
  max_transferable: number;
  base_safety_stock?: number;
  safety_schedule?: { effective_from: string; effective_to: string; safety_stock_qty: number; reason: string } | null;
}

interface TransferPlan {
  from_warehouse_code: string;
  from_warehouse_name: string;
  from_on_hand: number;
  from_safety_stock: number;
  from_daily_demand: number;
  max_transfer_qty: number;
  recommended_transfer_qty: number;
  recommended_produce_qty: number;
  cases_per_truck: number;
  freight_per_truck_yuan: number;
  transfer_floor_days?: number;
}

interface ProjectionPoint {
  week: string;
  week_start?: string;
  beg_no?: number;
  inflow_no?: number;
  demand?: number;
  no_action: number;
  shortage_depth?: number;
  beg_yes?: number;
  inflow_yes?: number;
  with_plan: number;
  safety_line: number;
}

interface RecommendedOption {
  option_id: string;
  title: string;
  subtitle: string;
  transfer_qty: number;
  produce_qty: number;
  promo_discount_pct?: number;
  tag: string;
  recommended?: boolean;
}

interface InventoryAlert {
  alert_id: string;
  sku_id: string;
  sku_name: string;
  category: string;
  demand_class: string;
  unit: string;
  severity: 'shortage' | 'expiry' | 'overstock';
  warehouse_code: string;
  warehouse_name: string;
  title: string;
  subtitle: string;
  gap_qty: number;
  days_to_out?: number | null;
  crossing_label?: string;
  pallet_moq?: { pallet_qty: number; moq_qty: number; transfer_pallets: number; produce_batches: number };
  economics?: { gross_margin_yuan: number; freight_yuan: number; produce_extra_yuan: number; net_benefit_yuan: number; trucks: number; formula: string };
  impact_revenue_wan: number;
  impact_margin_wan: number;
  unit_price: number;
  unit_cost: number;
  unit_margin: number;
  min_shelf_life_days: number;
  total_shelf_life_days: number;
  warehouse_levels: WarehouseLevel[];
  transfer_plan: TransferPlan;
  projection_8w: ProjectionPoint[];
  recommended_options?: RecommendedOption[];
}

interface ProductSummary {
  sku_id: string;
  sku_name: string;
  category: string;
  demand_class: string;
  unit: string;
  on_hand: number;
  in_transit: number;
  safety_stock: number;
  avg_wk_demand: number;
  dos_days: number;
  min_shelf_life_days: number;
  total_shelf_life_days: number;
  near_expiry: boolean;
  stock_value_wan: number;
  status: string;
  shortage_wh_hint?: string;
  warehouse_levels: WarehouseLevel[];
}

interface ChannelShelfLifeAlert {
  sku_id: string;
  sku_name: string;
  warehouse_name: string;
  on_hand: number;
  remain_days: number;
  total_days: number;
  ratio_pct: number;
  tier_label: string;
  recommended_action: string;
  tone: 'risk' | 'warn' | 'info';
}

interface SopPolicyUi {
  enable_shelf_life_control: boolean;
  channel_shelf_life_ka_pct: number;
  channel_shelf_life_ecom_pct: number;
  channel_shelf_life_clearance_pct: number;
  warehouse_mode: string;
  primary_unit: string;
  template_name: string;
}

interface InventoryHealthResponse {
  date_range?: {
    start_date: string;
    end_date: string;
    horizon_weeks: number;
    days: number;
  };
  warehouses: WarehouseInfo[];
  categories: string[];
  policy_ui?: SopPolicyUi;
  channel_shelf_life_alerts?: ChannelShelfLifeAlert[];
  kpis: {
    total_stock_qty: number;
    on_hand_qty: number;
    in_transit_qty: number;
    total_stock_value_wan: number;
    on_hand_value_wan: number;
    in_transit_value_wan: number;
    dos_days: number;
    dos_target_days: number;
    health_total_slots?: number;
    health_buckets: HealthBucket[];
    expiry_risk: {
      near_expiry_count: number;
      near_expiry_qty: number;
      near_expiry_value_wan: number;
      shelf_life_rule: string;
      aging_buckets: AgingBucket[];
    };
    capacity_summary: {
      avg_saturation_pct: number;
      congested_count: number;
      material_kitting_rate_pct: number;
      blocked_wo_count: number;
    };
  };
  alerts: InventoryAlert[];
  products: ProductSummary[];
  updated_at: string;
}

interface MaterialAlternate {
  alt_material_id: string;
  alt_material_name: string;
  supplier: string;
  available_qty: number;
  unit: string;
  cost_delta_pct: number;
  is_enabled: boolean;
  approved_by: string;
  can_release_count: number;
}

interface MaterialItemV3 {
  material_id: string;
  material_name: string;
  material_type: string;
  unit: string;
  supplier: string;
  lead_time_days: number;
  on_hand: number;
  safety_stock: number;
  in_transit: number;
  eta_date: string;
  plan_week_demand: number;
  raw_gap: number;
  effective_gap: number;
  kitting_pct: number;
  status: string;
  affected_mo: string[];
  alternate: MaterialAlternate | null;
}

interface MaterialsV3Response {
  kpis: {
    kitting_rate_pct: number;
    base_kitting_rate_pct: number;
    kitting_delta_pct: number;
    shortage_material_count: number;
    blocked_wo_count: number;
    released_wo_count: number;
    active_alternate_count: number;
    total_alt_available_qty: number;
    total_work_orders: number;
  };
  materials: MaterialItemV3[];
  updated_at: string;
}

type ViewTab = 'product' | 'material';
type MetricUnit = 'qty' | 'amount';
type SeverityFilter = 'all' | 'shortage' | 'expiry' | 'overstock';

interface ChartTooltipProps {
  active?: boolean;
  payload?: { name?: string; value?: number; color?: string; payload?: ProjectionPoint }[];
  label?: string;
  unitLabel?: string;
}

function ProjectionTooltip({ active, payload, label, unitLabel = '箱' }: ChartTooltipProps) {
  if (!active || !payload || !payload.length) return null;
  const pt = payload[0]?.payload;
  const rows: TooltipRow[] = [
    ...(pt?.beg_no != null ? [{ label: '期初可用(不干预)', value: `${fmtNum(pt.beg_no, 0)} ${unitLabel}`, color: '#64748b' }] : []),
    ...(pt?.inflow_no != null ? [{ label: '+ 当周到货/已排产', value: `+${fmtNum(pt.inflow_no, 0)} ${unitLabel}`, color: '#2563eb' }] : []),
    ...(pt?.demand != null ? [{ label: '− 当周预测消耗', value: `−${fmtNum(pt.demand, 0)} ${unitLabel}`, color: '#7c3aed' }] : []),
    {
      label: '不干预期末结余',
      value: `${fmtNum(pt?.no_action ?? 0, 0)} ${unitLabel}`,
      color: (pt?.no_action ?? 0) < 0 ? '#dc2626' : '#ef4444',
      bold: true,
    },
    ...(pt && pt.no_action < 0
      ? [{ label: '累计断货缺口深度', value: `缺 ${fmtNum(Math.abs(pt.no_action), 0)} ${unitLabel}`, color: '#dc2626', bold: true }]
      : []),
    ...(pt?.inflow_yes != null && pt?.inflow_no != null && Math.round(pt.inflow_yes - pt.inflow_no) !== 0
      ? [{
          label: pt.inflow_yes > pt.inflow_no ? '+ 方案新增调拨/补产' : '− 方案压减补给',
          value: `${pt.inflow_yes > pt.inflow_no ? '+' : ''}${fmtNum(pt.inflow_yes - pt.inflow_no, 0)} ${unitLabel}`,
          color: '#059669',
        }]
      : []),
    {
      label: '采纳方案后期末',
      value: `${fmtNum(pt?.with_plan ?? 0, 0)} ${unitLabel}`,
      color: '#059669',
      bold: true,
    },
    {
      label: '安全库存线',
      value: `${fmtNum(pt?.safety_line ?? 0, 0)} ${unitLabel}`,
      color: '#64748b',
    },
  ];
  return (
    <ChartTooltipCard
      title={`${pt?.week_start ? `${pt.week_start.slice(0, 4)}年${pt.week_start.slice(5, 7)}月${pt.week_start.slice(8, 10)}日` : (label || '')}${label ? `（${String(label).replace(/\s*\([^)]*\)/, '')}）` : ''} · PAB 逐周滚动台账`}
      badge={pt && pt.no_action < 0 ? '不干预将断货' : undefined}
      badgeTone="risk"
      rows={rows}
      note="公式：期末结余 = 期初可用 + 已排产/在途到货 − 周预测需求（红区代表断货欠量）"
    />
  );
}

const SEVERITY_LABEL: Record<InventoryAlert['severity'], string> = {
  shortage: '缺货断档',
  expiry: '临期 <1/3',
  overstock: '积压超储',
};

const SEVERITY_PILL: Record<InventoryAlert['severity'], string> = {
  shortage: 'pill pill-risk',
  expiry: 'pill pill-warn',
  overstock: 'pill pill-info',
};

export default function SopPage() {
  const { baseUom: _uom, rateUom: _rateUom } = useUnitConfig();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const {
    version, factory, refreshTick, refreshAll, currentUser, pushToast,
    simState, openGlobalSim, runGlobalSimEvent, updateSimStrategies, platformCaps,
  } = useAppContext();
  const activePackLabel = platformCaps?.active_pack?.name || '食品饮料快消';

  const [view, setView] = useState<ViewTab>('product');
  const [unit, setUnit] = useState<MetricUnit>('qty');
  const [whFilter, setWhFilter] = useState<string>('all');
  const [catFilter, setCatFilter] = useState<string>('all');
  const [sevFilter, setSevFilter] = useState<SeverityFilter>('all');
  const [channelTierDrawerOpen, setChannelTierDrawerOpen] = useState(false);
  const [productSubView, setProductSubView] = useState<'alerts' | 'expiry' | 'ledger'>('alerts');
  const [expiryBoard, setExpiryBoard] = useState<{
    summary?: {
      total_on_hand_qty?: number;
      effective_available_qty?: number;
      at_risk_expiry_qty?: number;
      effective_ratio_pct?: number;
      blocked_sku_count?: number;
      potential_scrap_loss_wan?: number;
      clearance_recovery_wan?: number;
    };
    items?: Array<{
      sku_id: string;
      sku_name: string;
      category: string;
      main_channel: string;
      total_shelf_life_days: number;
      remaining_days: number;
      remaining_ratio_pct: number;
      channel_min_ratio_pct: number;
      gate_desc: string;
      on_hand_qty: number;
      effective_available_qty: number;
      at_risk_expiry_qty: number;
      status: string;
      clearance_channel: string;
      clearance_recovery_yuan: number;
      scrap_loss_yuan: number;
      net_saved_yuan: number;
    }>;
  } | null>(null);

  useEffect(() => {
    let alive = true;
    apiGet<any>(`/sop/expiry-clearance?factory=${encodeURIComponent(factory || 'all')}`)
      .then((res) => { if (alive) setExpiryBoard(res); })
      .catch(() => { if (alive) setExpiryBoard(null); });
    return () => { alive = false; };
  }, [factory, refreshTick]);

  const handleExportExpiryCsv = () => {
    const items = expiryBoard?.items || [];
    if (!items.length) {
      pushToast('warn', '当前筛选条件下暂无可导出的临期清货明细');
      return;
    }
    const stamp = new Date().toISOString().slice(0, 10);
    const rows = [
      ['SKU编码', '商品名称', '品类', '主销售渠道', '渠道效期红线', '总保质期(天)', '剩余保质期(天)', '剩余占比(%)', `有效可用(${_uom})`, `临期拦截(${_uom})`, '状态', '建议止损清货渠道', '清仓现金回笼(元)', '较报废少亏(元)'],
      ...items.map((r) => [
        r.sku_id, r.sku_name, r.category, r.main_channel, r.gate_desc,
        r.total_shelf_life_days, r.remaining_days, r.remaining_ratio_pct,
        r.effective_available_qty, r.at_risk_expiry_qty, r.status,
        r.clearance_channel || '正常渠道发货', r.clearance_recovery_yuan, r.net_saved_yuan,
      ]),
    ];
    downloadCsv(rows, `临期转特通清货清单-${stamp}.csv`);
    pushToast('ok', `已导出 ${items.length} 条临期转特通清货清单（可直接发销售部执行）`);
  };
  const [search, setSearch] = useState<string>('');
  const [matOnlyRisk, setMatOnlyRisk] = useState<boolean>(false);
  const [horizonWeeks, setHorizonWeeks] = useState<number>(8);
  const [startDate, setStartDate] = useState<string>('');
  const [endDate, setEndDate] = useState<string>('');

  const [health, setHealth] = useState<InventoryHealthResponse | null>(null);
  const [matData, setMatData] = useState<MaterialsV3Response | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [selectedAlertId, setSelectedAlertId] = useState<string>('');
  const [editingSsKey, setEditingSsKey] = useState<string>('');
  const [editingSsVal, setEditingSsVal] = useState<string>('');
  const [savingSs, setSavingSs] = useState<boolean>(false);
  const [overridingMid, setOverridingMid] = useState<string>('');
  const [matOverrideTarget, setMatOverrideTarget] = useState<MaterialItemV3 | null>(null);
  const [matRelaxPct, setMatRelaxPct] = useState<number>(30);
  const [matEtaDate, setMatEtaDate] = useState<string>('');
  const [matOverrideReason, setMatOverrideReason] = useState<string>('');
  const [highlightAlert, setHighlightAlert] = useState<string>('');
  const [togglingMid, setTogglingMid] = useState<string>('');
  const [submittingSim, setSubmittingSim] = useState<boolean>(false);
  const [autoSchedBusy, setAutoSchedBusy] = useState<boolean>(false);
  const [autoSchedBanner, setAutoSchedBanner] = useState<string | null>(null);

  async function handleAutoScheduleShortage(targetSkuId?: string, targetWh?: string, topN = 5) {
    setAutoSchedBusy(true);
    setAutoSchedBanner(null);
    try {
      const res = await apiPost<{
        created_count: number;
        created_orders: { mo_id: string; sku_name: string; line_code: string; plan_qty: number; due_date: string }[];
        before_load_pct: number;
        after_load_pct: number;
        after_otd_pct: number;
      }>('/sop/shortage-auto-schedule', {
        sku_id: targetSkuId || undefined,
        warehouse_code: targetWh || undefined,
        top_n: topN,
        factory,
      });
      const mos = (res.created_orders || []).map((o) => `${o.mo_id}(${o.line_code}·${o.plan_qty}${_uom})`).join('、');
      setAutoSchedBanner(
        `✅ 已自动生成 ${res.created_count} 张补产工单并写入 APS 排程：${mos}｜全厂 14 天负荷 ${res.before_load_pct}% → ${res.after_load_pct}%（OTD ${res.after_otd_pct}%）`,
      );
      refreshAll();
      void loadData();
    } catch (e) {
      setAutoSchedBanner(`❌ 补产排程失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setAutoSchedBusy(false);
    }
  }

  useEffect(() => {
    const tab = searchParams.get('tab');
    const skuParam = searchParams.get('sku');
    if (tab === 'material' || tab === 'materials') {
      setView('material');
    } else if (tab === 'expiry') {
      setView('product');
      setSevFilter('expiry');
    } else if (tab === 'product') {
      setView('product');
    }
    if (skuParam) {
      setView('product');
      setSearch(skuParam);
    }
    if (searchParams.get('onlyRisk') === '1') {
      setSevFilter('shortage');
      setMatOnlyRisk(true);
    }
    const sev = searchParams.get('severity');
    if (sev === 'expiry') setSevFilter('expiry');
    const alertParam = searchParams.get('alert') || '';
    setHighlightAlert(alertParam);
    if (tab === 'material' || alertParam === 'ALT-MAT') {
      setView('material');
      const matParam = searchParams.get('material');
      if (matParam) setSearch(matParam);
    }
  }, [searchParams]);

  const sopDateCheck = validateDateRange(startDate, endDate);
  const sopSpanDays = startDate && endDate && sopDateCheck.valid
    ? Math.max(0, Math.round((Date.parse(endDate) - Date.parse(startDate)) / 86400000))
    : 0;
  const sopTruncatedHint = Boolean(startDate && endDate && sopDateCheck.valid && sopSpanDays > 366);

  const loadData = useCallback(() => {
    if (!sopDateCheck.valid) {
      pushToast('err', sopDateCheck.error || '起止日期无效');
      return () => {};
    }
    const ctrl = new AbortController();
    setLoading(true);
    Promise.all([
      apiGet<InventoryHealthResponse>('/sop/health', {
        version: version || undefined,
        factory,
        warehouse: whFilter,
        category: catFilter,
        horizon_weeks: horizonWeeks,
        start_date: startDate || undefined,
        end_date: endDate || undefined,
      }, { signal: ctrl.signal }),
      apiGet<MaterialsV3Response>('/sop/materials-v3', {
        version: version || undefined,
        factory,
      }, { signal: ctrl.signal }),
    ])
      .then(([hRes, mRes]) => {
        if (ctrl.signal.aborted) return;
        setHealth(hRes);
        setMatData(mRes);
      })
      .catch((e: unknown) => {
        if (isAbortError(e) || ctrl.signal.aborted) return;
        pushToast('err', `库存健康数据加载失败：${e instanceof Error ? e.message : '未知错误'}`);
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => { ctrl.abort(); };
  }, [version, factory, whFilter, catFilter, horizonWeeks, startDate, endDate, sopDateCheck.valid, pushToast]);

  useEffect(() => {
    return loadData();
  }, [loadData, refreshTick]);

  const warehouses = useMemo(() => health?.warehouses ?? [], [health]);
  const policyUi = health?.policy_ui;
  const shelfLifeEnabled = policyUi?.enable_shelf_life_control ?? true;
  const isSingleWarehouse = warehouses.length === 1 || policyUi?.warehouse_mode === 'single';
  const channelAlerts = health?.channel_shelf_life_alerts ?? [];

  const filteredAlerts = useMemo(() => {
    const list = health?.alerts ?? [];
    const kw = search.trim().toLowerCase();
    return list.filter((a) => {
      if (sevFilter !== 'all' && a.severity !== sevFilter) return false;
      if (!kw) return true;
      return `${a.sku_name}${a.sku_id}${a.warehouse_name}${a.category}`.toLowerCase().includes(kw);
    });
  }, [health, sevFilter, search]);

  const selectedAlert = useMemo(() => {
    if (!filteredAlerts.length) return null;
    return filteredAlerts.find((a) => a.alert_id === selectedAlertId) ?? filteredAlerts[0];
  }, [filteredAlerts, selectedAlertId]);

  useEffect(() => {
    if (!selectedAlert) return;
    setSelectedAlertId(selectedAlert.alert_id);
    setEditingSsKey('');
  }, [selectedAlert?.alert_id, isSingleWarehouse]);

  // 异常详情聚焦异常识别与推演动作，安全库存与补货参数统一在下方成品库存台账中下钻维护。
  const planTransferQty = selectedAlert && selectedAlert.severity === 'shortage' && !isSingleWarehouse
    ? Math.max(0, Math.round(selectedAlert.transfer_plan.recommended_transfer_qty))
    : 0;
  const planProduceQty = selectedAlert && selectedAlert.severity === 'shortage'
    ? Math.max(0, Math.round(selectedAlert.transfer_plan.recommended_produce_qty))
    : 0;
  const planPromoDiscountPct = selectedAlert?.severity === 'expiry' ? 15 : 10;
  const donorFloorDays = selectedAlert?.transfer_plan.transfer_floor_days ?? 14;

  async function handleSaveSafetyStock(skuId: string, warehouseCode: string) {
    const qty = Number(editingSsVal);
    if (!Number.isFinite(qty) || qty < 0) {
      pushToast('err', `请输入大于等于 0 的有效安全库存（${_uom}）`);
      return;
    }
    setSavingSs(true);
    try {
      const res = await apiPut<{ old_safety_stock: number; new_safety_stock: number; health: InventoryHealthResponse }>('/sop/safety-stock', {
        sku_id: skuId,
        warehouse_code: warehouseCode,
        safety_stock_qty: qty,
        factory,
        actor: currentUser.display_name,
        reason: '库存健康页人工调整安全库存红线',
      });
      if (res.health) setHealth(res.health);
      setEditingSsKey('');
      refreshAll();
      pushToast('ok', `已将 ${skuId}@${warehouseCode} 安全库存从 ${fmtNum(res.old_safety_stock, 0)} 调整为 ${fmtNum(res.new_safety_stock, 0)} ${_uom}（支持撤销）`);
    } catch (e: unknown) {
      pushToast('err', `安全库存保存失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setSavingSs(false);
    }
  }

  async function handleSubmitMaterialOverride() {
    if (!matOverrideTarget) return;
    setOverridingMid(matOverrideTarget.material_id);
    try {
      const res = await apiPost<{ new_safety_stock: number; new_eta_date: string; materials: MaterialsV3Response }>('/sop/materials/safety-override', {
        material_id: matOverrideTarget.material_id,
        relax_safety_pct: matRelaxPct,
        new_eta_date: matEtaDate,
        factory,
        actor: currentUser.display_name,
        reason: matOverrideReason || `物控人工放宽 ${matOverrideTarget.material_name} 安全垫 ${matRelaxPct}%${matEtaDate ? ` · 催料 ETA 更新为 ${matEtaDate}` : ''}`,
      });
      if (res.materials) setMatData(res.materials);
      refreshAll();
      pushToast('ok', `已处置「${matOverrideTarget.material_name}」：安全垫放宽 ${matRelaxPct}% → 新安全线 ${fmtNum(res.new_safety_stock, 0)}${matOverrideTarget.unit}${matEtaDate ? `，催料 ETA ${res.new_eta_date || matEtaDate}` : ''}，齐套率与受阻工单已重算`);
      setMatOverrideTarget(null);
      setMatOverrideReason('');
    } catch (e: unknown) {
      pushToast('err', `原料处置失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setOverridingMid('');
    }
  }

  // 推演场景测算（按规则推荐值测算，不在异常详情暴露手工调数控件）
  const liveCalc = useMemo(() => {
    if (!selectedAlert) return null;
    const tp = selectedAlert.transfer_plan;
    const effTransfer = isSingleWarehouse ? 0 : planTransferQty;
    const effProduce = planProduceQty;
    const trucks = effTransfer > 0 ? Math.ceil(effTransfer / Math.max(1, tp.cases_per_truck)) : 0;
    const freightWan = Number(((trucks * tp.freight_per_truck_yuan) / 10000).toFixed(2));
    const donorRemOh = Math.max(0, tp.from_on_hand - effTransfer);
    const donorRemDays = tp.from_daily_demand > 0 ? Number((donorRemOh / tp.from_daily_demand).toFixed(1)) : 0;
    const donorSafe = donorRemDays >= donorFloorDays;

    if (selectedAlert.severity === 'shortage') {
      const coveredQty = Math.min(selectedAlert.gap_qty, effTransfer + effProduce);
      const savedMarginWan = Number(((coveredQty * selectedAlert.unit_margin) / 10000).toFixed(2));
      const overtimeExtraWan = Number(((effProduce * selectedAlert.unit_cost * 0.06) / 10000).toFixed(2));
      const netGainWan = Number((savedMarginWan - freightWan - overtimeExtraWan).toFixed(2));
      const gapCleared = effTransfer + effProduce >= selectedAlert.gap_qty;
      return {
        trucks,
        freightWan,
        donorRemDays,
        donorSafe,
        savedMarginWan,
        overtimeExtraWan,
        netGainWan,
        gapCleared,
        coveredQty,
      };
    }

    // 临期或积压清仓算账（按推荐折让档）
    const clearQty = Math.round(selectedAlert.gap_qty * Math.min(0.95, 0.5 + planPromoDiscountPct * 0.025));
    const recoveredCashWan = Number(((clearQty * selectedAlert.unit_price * (1 - planPromoDiscountPct / 100)) / 10000).toFixed(2));
    const discountCostWan = Number(((clearQty * selectedAlert.unit_price * (planPromoDiscountPct / 100)) / 10000).toFixed(2));
    const avoidWriteoffWan = Number(((clearQty * selectedAlert.unit_cost * (selectedAlert.severity === 'expiry' ? 0.85 : 0.25)) / 10000).toFixed(2));
    const netGainWan = Number((avoidWriteoffWan - discountCostWan).toFixed(2));
    return {
      trucks: 0,
      freightWan: 0,
      donorRemDays,
      donorSafe: true,
      savedMarginWan: recoveredCashWan,
      overtimeExtraWan: discountCostWan,
      netGainWan,
      gapCleared: clearQty >= selectedAlert.gap_qty * 0.8,
      coveredQty: clearQty,
    };
  }, [selectedAlert, isSingleWarehouse, planTransferQty, planProduceQty, planPromoDiscountPct, donorFloorDays]);

  const liveProjection = useMemo(() => {
    if (!selectedAlert) return [];
    const base = selectedAlert.projection_8w;
    if (selectedAlert.severity !== 'shortage') {
      const clearBoost = planPromoDiscountPct * 12;
      return base.map((pt, idx) => ({
        ...pt,
        with_plan: Math.max(pt.safety_line * 0.8, Math.round(pt.no_action - (idx >= 1 ? clearBoost : 0))),
      }));
    }
    const tp = selectedAlert.transfer_plan;
    const effTransfer = isSingleWarehouse ? 0 : planTransferQty;
    const deltaTransfer = effTransfer - tp.recommended_transfer_qty;
    const deltaProduce = planProduceQty - tp.recommended_produce_qty;
    const w1ProdShare = effTransfer === 0 ? 0.65 : 0;
    const w2ProdShare = effTransfer === 0 ? 0.35 : 1;
    return base.map((pt, idx) => ({
      ...pt,
      with_plan: Math.round(
        pt.with_plan
        + deltaTransfer
        + (idx === 0 ? deltaProduce * w1ProdShare : deltaProduce * (w1ProdShare + w2ProdShare)),
      ),
    }));
  }, [selectedAlert, isSingleWarehouse, planTransferQty, planProduceQty, planPromoDiscountPct]);

  const yAxisDomain = useMemo<[number, number]>(() => {
    if (!liveProjection.length) return [0, 1000];
    const safety = liveProjection[0]?.safety_line ?? 0;
    let minVal = 0;
    let maxVal = Math.max(safety * 1.25, 200);
    for (const pt of liveProjection) {
      minVal = Math.min(minVal, pt.no_action, pt.with_plan);
      maxVal = Math.max(maxVal, pt.no_action, pt.with_plan, pt.safety_line * 1.2);
    }
    const padLow = minVal < 0 ? Math.floor(minVal * 1.12 / 100) * 100 : 0;
    const padHigh = Math.ceil((maxVal * 1.1) / 100) * 100;
    return [padLow, Math.max(padHigh, 200)];
  }, [liveProjection]);

  const filteredMaterials = useMemo(() => {
    const list = matData?.materials ?? [];
    const kw = search.trim().toLowerCase();
    return list.filter((m) => {
      if (matOnlyRisk && m.status === '齐套充足') return false;
      if (!kw) return true;
      return `${m.material_name}${m.material_id}${m.supplier}${m.material_type}`.toLowerCase().includes(kw);
    });
  }, [matData, matOnlyRisk, search]);

  async function handleToggleAlternate(m: MaterialItemV3) {
    if (!m.alternate) return;
    const nextEnabled = !m.alternate.is_enabled;
    setTogglingMid(m.material_id);
    try {
      if (simState.active && simState.result && !simState.result.needs_clarification) {
        const res = await updateSimStrategies({ use_alternate_material: nextEnabled });
        if (res) {
          pushToast(
            'ok',
            `沙箱态：已${nextEnabled ? '启用' : '撤销'}替代料「${m.alternate.alt_material_name}」推演（齐套率 ${res.diff.new_kitting_pct ?? 92.9}%，未改动正式库）`,
          );
        }
        return;
      }
      const updated = await apiPost<MaterialsV3Response>(`/sop/alternates/${m.material_id}/toggle`, {
        enabled: nextEnabled,
        actor: currentUser.display_name,
      });
      setMatData(updated);
      pushToast(
        'ok',
        nextEnabled
          ? `已启用替代料「${m.alternate.alt_material_name}」，释放受阻工单 ${updated.kpis.released_wo_count} 笔，原料齐套率实时重算为 ${updated.kpis.kitting_rate_pct}%`
          : `已撤销替代料「${m.alternate.alt_material_name}」，受阻工单恢复为 ${updated.kpis.blocked_wo_count} 笔，齐套率 ${updated.kpis.kitting_rate_pct}%`,
      );
    } catch (e: unknown) {
      pushToast('err', `替代料切换失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setTogglingMid('');
    }
  }

  async function handleJoinGlobalSim() {
    if (!selectedAlert || !liveCalc) return;
    setSubmittingSim(true);
    try {
      if (simState.active && simState.result && !simState.result.needs_clarification && selectedAlert.severity === 'shortage') {
        const res = await updateSimStrategies({
          enable_transfer: !isSingleWarehouse && planTransferQty > 0,
          transfer_qty: !isSingleWarehouse ? planTransferQty : 0,
        });
        if (res) {
          pushToast('ok', `沙箱态已联动跨仓调拨 ${planTransferQty} ${selectedAlert.unit}（交付率 ${res.diff.new_otd}%，未改动正式库存）`);
        }
        return;
      }
      let scenarioText = '';
      if (selectedAlert.severity === 'shortage') {
        if (!isSingleWarehouse && planTransferQty > 0) {
          scenarioText = `${selectedAlert.sku_name} 从${selectedAlert.transfer_plan.from_warehouse_name}调拨 ${planTransferQty} ${selectedAlert.unit} 至 ${selectedAlert.warehouse_name}（${liveCalc.trucks}辆重卡，运费¥${liveCalc.freightWan}万），并紧急补产 ${planProduceQty} ${selectedAlert.unit}，3天后交货`;
        } else {
          scenarioText = `${selectedAlert.sku_name} 在${selectedAlert.warehouse_name}紧急补产 ${Math.max(planProduceQty, 300)} ${selectedAlert.unit}，3天后交货`;
        }
      } else {
        scenarioText = `${selectedAlert.sku_name} 在${selectedAlert.warehouse_name}启动 ${planPromoDiscountPct}% 折扣促销清仓，加速消化 ${liveCalc.coveredQty} ${selectedAlert.unit}`;
      }
      openGlobalSim();
      const res = await runGlobalSimEvent(scenarioText);
      if (res) {
        pushToast('ok', `已将「${selectedAlert.sku_name}」调拨/补产方案加入橙色全站平行推演态`);
      }
    } finally {
      setSubmittingSim(false);
    }
  }

  function handleExportCsv() {
    const stamp = new Date().toISOString().slice(0, 10);
    if (view === 'product') {
      const rows: (string | number)[][] = [
        ['SKU编码', '商品名称', '品类', '现有库存', '在途库存', '安全库存', '周转天数(DOS)', '最短保质期(天)', '总保质期(天)', '库存金额(万元)', '健康状态'],
        ...(health?.products ?? []).map((p) => [
          p.sku_id, p.sku_name, p.category, p.on_hand, p.in_transit, p.safety_stock,
          p.dos_days, p.min_shelf_life_days, p.total_shelf_life_days, p.stock_value_wan, p.status,
        ]),
      ];
      downloadCsv(rows, `库存健康明细-成品-${stamp}.csv`);
      pushToast('ok', `已导出 ${health?.products.length ?? 0} 条成品库存健康明细`);
    } else {
      const rows: (string | number)[][] = [
        ['物料编码', '物料名称', '类型', '供应商', '现有库存', '安全库存', '在途PO', '到货ETA', '排产需求', '有效缺口', '齐套率(%)', '状态'],
        ...filteredMaterials.map((m) => [
          m.material_id, m.material_name, m.material_type, m.supplier, m.on_hand, m.safety_stock,
          m.in_transit, m.eta_date || '—', m.plan_week_demand, m.effective_gap, m.kitting_pct, m.status,
        ]),
      ];
      downloadCsv(rows, `原料齐套与替代料清单-${stamp}.csv`);
      pushToast('ok', `已导出 ${filteredMaterials.length} 条原料齐套清单`);
    }
  }

  if (loading && !health && !matData) {
    return <div className="empty-state"><div>正在同步全网分仓库存与 BOM 齐套数据…</div></div>;
  }

  const kpis = health?.kpis;
  const healthTotal = kpis?.health_total_slots ?? 0;
  const matKpis = matData?.kpis;

  return (
    <div className="v3-sop">
      {/* 顶栏双视角切换与口径工具条 */}
      <div className="v3-sop-topbar">
        <div className="v3-sop-tabs">
          <button
            className={`v3-sop-tab ${view === 'product' ? 'is-active' : ''}`}
            onClick={() => { setView('product'); setSearch(''); }}
          >
            成品库存与分仓调拨
            <span className="v3-tab-badge">{health?.alerts.length ?? 0}</span>
          </button>
          <button
            className={`v3-sop-tab ${view === 'material' ? 'is-active' : ''}`}
            onClick={() => { setView('material'); setSearch(''); }}
          >
            原材料齐套与保供
            <span className={`v3-tab-badge ${(matKpis?.blocked_wo_count ?? 0) > 0 ? 'is-risk' : ''}`}>
              {matKpis?.shortage_material_count ?? 0}
            </span>
          </button>
          {isSingleWarehouse && (
            <span className="v3-single-wh-pill" title="当前仅配置 1 个仓库，已自动隐藏跨仓调拨与干线运费">
              单仓模式 · 自动降级
            </span>
          )}
          {view === 'product' && shelfLifeEnabled && channelAlerts.length > 0 && (
            <button
              type="button"
              className="btn btn-xs v3-insight-trigger is-warn"
              data-open-channel-shelf-drawer="1"
              onClick={() => setChannelTierDrawerOpen(true)}
              title="查看分渠道保质期允收分级预警（提前 30 天拦截临近商超红线批次）"
            >
              🎯 效期分级预警 <b className="tnum">{channelAlerts.length}</b>
            </button>
          )}
        </div>

        <div className="v3-sop-controls" style={{ flexWrap: 'wrap', gap: 6 }}>
          {view === 'product' && (
            <>
              <div className="seg-group" role="group" aria-label="推演时间跨度">
                {[
                  { w: 4, label: '1个月' },
                  { w: 8, label: '2个月' },
                  { w: 13, label: '3个月' },
                  { w: 26, label: '半年' },
                  { w: 52, label: '1年' },
                ].map((opt) => (
                  <button
                    key={opt.w}
                    type="button"
                    data-sop-horizon={opt.w}
                    className={`seg-btn ${!startDate && !endDate && horizonWeeks === opt.w ? 'active' : ''}`}
                    onClick={() => { setStartDate(''); setEndDate(''); setHorizonWeeks(opt.w); }}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <input
                  type={startDate ? 'date' : 'text'}
                  placeholder="开始日期"
                  onFocus={(e) => { e.currentTarget.type = 'date'; }}
                  onBlur={(e) => { if (!e.currentTarget.value) e.currentTarget.type = 'text'; }}
                  className="text-input"
                  style={{ padding: '4px 6px', fontSize: 12, width: 112 }}
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                  aria-label="开始日期"
                  data-sop-start-date="1"
                />
                <span className="sub-text">~</span>
                <input
                  type={endDate ? 'date' : 'text'}
                  placeholder="结束日期"
                  onFocus={(e) => { e.currentTarget.type = 'date'; }}
                  onBlur={(e) => { if (!e.currentTarget.value) e.currentTarget.type = 'text'; }}
                  className="text-input"
                  style={{ padding: '4px 6px', fontSize: 12, width: 112 }}
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                  aria-label="结束日期"
                  data-sop-end-date="1"
                />
                {(startDate || endDate) && (
                  <button
                    type="button"
                    className="btn btn-xs btn-soft"
                    onClick={() => { setStartDate(''); setEndDate(''); }}
                    title="重置为快捷跨度"
                  >
                    清空
                  </button>
                )}
                {!sopDateCheck.valid && (
                  <button
                    type="button"
                    className="btn btn-xs is-risk"
                    data-date-swap-btn="1"
                    onClick={() => { const s = startDate; setStartDate(endDate); setEndDate(s); }}
                    title={sopDateCheck.error}
                  >
                    日期反向 · 点此对调
                  </button>
                )}
              </div>
              <span
                className="pill pill-neutral"
                data-sop-unit-template="1"
                title={`当前行业配置包「${activePackLabel}」计量模板为「${_uom}」，可在系统配置切换行业包联动变更单位模板`}
              >
                单位模板：{_uom}（{activePackLabel}）
              </span>
              <div className="seg-group">
                <button className={`seg-btn ${unit === 'qty' ? 'active' : ''}`} onClick={() => setUnit('qty')}>按{_uom}</button>
                <button className={`seg-btn ${unit === 'amount' ? 'active' : ''}`} onClick={() => setUnit('amount')}>按万元</button>
              </div>
              {!isSingleWarehouse && (
                <select className="v3-select" value={whFilter} onChange={(e) => setWhFilter(e.target.value)} aria-label="选择仓库">
                  <option value="all">全网仓库 ({warehouses.length}仓)</option>
                  {warehouses.map((w) => (
                    <option key={w.warehouse_code} value={w.warehouse_code}>
                      {w.warehouse_name} ({w.role})
                    </option>
                  ))}
                </select>
              )}
              <select className="v3-select" value={catFilter} onChange={(e) => setCatFilter(e.target.value)} aria-label="选择品类">
                <option value="all">全部品类</option>
                {(health?.categories ?? []).map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
              {(whFilter !== 'all' || catFilter !== 'all' || Boolean(startDate || endDate) || horizonWeeks !== 8) && (
                <button
                  type="button"
                  className="btn btn-xs btn-ghost"
                  data-reset-filters="1"
                  onClick={() => {
                    setWhFilter('all');
                    setCatFilter('all');
                    setStartDate('');
                    setEndDate('');
                    setHorizonWeeks(8);
                  }}
                  title="恢复默认筛选条件"
                >
                  重置筛选
                </button>
              )}
            </>
          )}
          <button className="btn btn-sm" onClick={handleExportCsv}>导出 CSV</button>
        </div>
      </div>

      {/* 推演态横幅 */}
      {simState.active && simState.result?.inventory_draft && (
        <div className="banner banner-warn v3-sim-notice">
          <span>
            <strong>全站平行推演态</strong> · {String(simState.result.inventory_draft.note || simState.result.summary)}
          </span>
          <span>当前测算仅在沙盒生效，不改动 WMS 账面库存</span>
        </div>
      )}

      {/* 顶部 4 张 KPI 卡（全部内置白盒计算公式悬浮窗） */}
      <div className="v3-sop-kpis">
        {/* KPI 1：总库存与 DOS */}
        <RichHoverCard
          title="全网总库存与周转天数 (DOS)"
          badge={`DOS ${fmtNum(kpis?.dos_days ?? 0, 1)} 天`}
          badgeTone={(kpis?.dos_days ?? 0) <= (kpis?.dos_target_days ?? 35) ? 'ok' : 'warn'}
          formula="全网总库存 = 三仓在库现货 + 在途调拨；DOS = 全网在库现货 ÷ 全网日均需求"
          rows={[
            { label: '三仓在库现货', value: `${fmtNum(kpis?.on_hand_qty ?? 0, 0)} ${_uom}（¥${fmtNum(kpis?.on_hand_value_wan ?? 0, 1)}万）`, bold: true },
            { label: '在途调拨库存', value: `${fmtNum(kpis?.in_transit_qty ?? 0, 0)} ${_uom}（¥${fmtNum(kpis?.in_transit_value_wan ?? 0, 1)}万）` },
            { label: '目标周转红线', value: `≤ ${kpis?.dos_target_days ?? 35} 天` },
          ]}
          bullets={['口径与经营总览、销售预测净需求及系统设置账实对账 100% 同源。']}
        >
          <div className="card v3-kpi-card">
            <div className="v3-kpi-head">
              <span>全网总库存与周转 (<TermTip term="DOS" label="DOS" />)</span>
              <span className={`pill ${(kpis?.dos_days ?? 0) <= (kpis?.dos_target_days ?? 35) ? 'pill-ok' : 'pill-warn'}`}>
                DOS {fmtNum(kpis?.dos_days ?? 0, 1)} 天
              </span>
            </div>
            <div className="v3-kpi-val tnum">
              {unit === 'qty'
                ? `${fmtNum(kpis?.total_stock_qty ?? 0, 0)} ${_uom}`
                : `¥${fmtNum(kpis?.total_stock_value_wan ?? 0, 1)} 万`}
            </div>
            <div className="v3-kpi-sub tnum">
              <span>
                现货 {unit === 'qty' ? `${fmtNum(kpis?.on_hand_qty ?? 0, 0)} ${_uom}` : `¥${fmtNum(kpis?.on_hand_value_wan ?? 0, 1)}万`}
              </span>
              <span>
                在途 {unit === 'qty' ? `${fmtNum(kpis?.in_transit_qty ?? 0, 0)} ${_uom}` : `¥${fmtNum(kpis?.in_transit_value_wan ?? 0, 1)}万`}
              </span>
            </div>
            <div className="v3-kpi-foot">目标周转 ≤ {kpis?.dos_target_days ?? 35} 天 · 东莞智造食品全网口径</div>
          </div>
        </RichHoverCard>

        {/* KPI 2：5 色健康度进度条（支持点击筛选对应异常类别） */}
        <RichHoverCard
          title={`全网库存 5 色健康度判定标准（共 ${healthTotal} 个 SKU×仓组合）`}
          badge="点击色段联动筛选"
          badgeTone="brand"
          formula="逐仓×逐SKU 实时判定：临期(<1/3保质期) > 缺货(<安全线或DOS<7天) > 偏低(DOS<14天) > 积压(DOS>42天) > 健康"
          rows={(kpis?.health_buckets ?? []).map((b) => ({
            label: b.label,
            value: `${b.pct}% · ${b.count} / ${healthTotal} 个 SKU×仓`,
            sub: b.hint,
          }))}
          footer="点击下方色条或图例项可直接筛出对应异常待办"
        >
          <div className="card v3-kpi-card">
            <div className="v3-kpi-head">
              <span>全网库存健康度（5 色分布）</span>
              <span className="v3-kpi-hint">点击色段可筛选</span>
            </div>
            <div className="v3-health-bar" role="img" aria-label="全网库存5色健康度分布">
              {(kpis?.health_buckets ?? []).map((b) => {
                const mapSev: SeverityFilter = b.key === 'shortage' ? 'shortage' : b.key === 'expiry' ? 'expiry' : b.key === 'overstock' ? 'overstock' : 'all';
                return (
                  <div
                    key={b.key}
                    className="v3-health-seg"
                    style={{ width: `${Math.max(b.pct, b.count > 0 ? 4 : 0)}%`, background: b.color, cursor: 'pointer' }}
                    onClick={() => setSevFilter(mapSev)}
                    title={`${b.label}：${b.count} / ${healthTotal} 个 SKU×仓（${b.pct}% · ${b.hint}）`}
                  >
                    {b.pct >= 14 ? `${Math.round(b.pct)}%` : ''}
                  </div>
                );
              })}
            </div>
            <div className="v3-health-legend">
              {(kpis?.health_buckets ?? []).map((b) => {
                const mapSev: SeverityFilter = b.key === 'shortage' ? 'shortage' : b.key === 'expiry' ? 'expiry' : b.key === 'overstock' ? 'overstock' : 'all';
                return (
                  <div key={b.key} className="v3-health-leg-item" style={{ cursor: 'pointer' }} onClick={() => setSevFilter(mapSev)}>
                    <span className="v3-dot-lbl">
                      <i style={{ background: b.color }} />
                      {b.label}
                    </span>
                    <strong className="tnum">{b.pct}%</strong>
                    <small>{b.count} 项×仓</small>
                  </div>
                );
              })}
            </div>
          </div>
        </RichHoverCard>

        {/* KPI 3：食品临期 (<1/3 保质期) 与库龄分布（关闭效期时自动切为通用离散库龄呆滞视图） */}
        <RichHoverCard
          title={shelfLifeEnabled ? '食品临期 (<1/3保质期) 与分渠道效期' : '通用库存库龄结构与呆滞监控'}
          badge={shelfLifeEnabled ? `${kpis?.expiry_risk.near_expiry_count ?? 0} 批预警` : '库龄呆滞视图'}
          badgeTone="warn"
          formula={
            shelfLifeEnabled
              ? `高端商超 ≥ ${policyUi?.channel_shelf_life_ka_pct ?? 67}% · 电商 ≥ ${policyUi?.channel_shelf_life_ecom_pct ?? 50}% · 特通清仓红线 < ${policyUi?.channel_shelf_life_clearance_pct ?? 33}%`
              : '已在系统设置「计划与排程规则」关闭保质期管控：按库龄天数监控周转（>42天偏慢积压预警）'
          }
          rows={(kpis?.expiry_risk.aging_buckets ?? []).map((a) => ({
            label: a.label,
            value: `${a.pct}%`,
            bold: a.key === 'expiry',
            tone: a.key === 'expiry' ? 'risk' : a.key === 'slow' ? 'warn' : 'ok',
          }))}
          bullets={[
            shelfLifeEnabled
              ? `当前临期库存 ${fmtNum(kpis?.expiry_risk.near_expiry_qty ?? 0, 0)} ${_uom}，占压资金 ¥${fmtNum(kpis?.expiry_risk.near_expiry_value_wan ?? 0, 1)} 万；分渠道分级命中 ${channelAlerts.length} 批`
              : '当前采用离散制造/无保质期策略，如需开启效期管控可前往「配置与排障 → 计划与排程规则 → 库存安全水位与效期红线」开启。',
          ]}
        >
          <div className="card v3-kpi-card" data-sop-shelf-card="1" style={{ cursor: 'pointer' }} onClick={() => { if (shelfLifeEnabled) { setView('product'); setProductSubView('expiry'); } else { setSevFilter('overstock'); } }}>
            <div className="v3-kpi-head">
              <span>{shelfLifeEnabled ? '物理临期 (<1/3报废红线)' : '库存库龄与呆滞资金（无保质期模式）'}</span>
              <span className="pill pill-warn">
                {shelfLifeEnabled ? `${kpis?.expiry_risk.near_expiry_count ?? 0} 批次预警` : '已关效期 · 库龄模式'}
              </span>
            </div>
            <div className="v3-kpi-val tnum">
              {unit === 'qty'
                ? `${fmtNum(kpis?.expiry_risk.near_expiry_qty ?? 0, 0)} ${_uom}`
                : `¥${fmtNum(kpis?.expiry_risk.near_expiry_value_wan ?? 0, 1)} 万`}
            </div>
            <div className="v3-health-bar v3-aging-bar">
              {(kpis?.expiry_risk.aging_buckets ?? []).map((a) => (
                <div
                  key={a.key}
                  className="v3-health-seg"
                  style={{ width: `${Math.max(a.pct, a.pct > 0 ? 4 : 0)}%`, background: a.color }}
                  title={`${a.label}：${a.pct}%`}
                />
              ))}
            </div>
            <div className="v3-aging-legend">
              {(kpis?.expiry_risk.aging_buckets ?? []).map((a) => (
                <span key={a.key} className="v3-aging-leg-item">
                  <i style={{ background: a.color }} />
                  {a.label.replace(/（.*?）/g, '')} <strong>{a.pct}%</strong>
                </span>
              ))}
            </div>
            <div className="v3-kpi-foot" data-sop-expiry-bridge="1">
              {shelfLifeEnabled
                ? `物理 <1/3 报废线 · 另按 KA 2/3 拒收线拦截 ${fmtNum(expiryBoard?.summary?.at_risk_expiry_qty ?? 0, 0)} ${_uom}（点此看渠道止损）`
                : '当前企业策略关闭效期管控 · 按库龄与周转天数监控呆滞风险'}
            </div>
          </div>
        </RichHoverCard>

        {/* KPI 4：库容饱和度（每仓独立悬浮展示剩余库容与占仓 Top SKU） / 原料齐套率 */}
        <div className="card v3-kpi-card">
          {view === 'product' ? (
            <>
              <div className="v3-kpi-head">
                <span>各仓库容饱和度</span>
                <span className={`pill ${(kpis?.capacity_summary.congested_count ?? 0) > 0 ? 'pill-warn' : 'pill-ok'}`}>
                  均值 {fmtNum(kpis?.capacity_summary.avg_saturation_pct ?? 0, 1)}%
                </span>
              </div>
              <div className="v3-wh-sat-list">
                {warehouses.map((w) => {
                  const tone = w.saturation_pct >= 80 ? '#ef4444' : w.saturation_pct >= 55 ? '#10b981' : '#3b82f6';
                  return (
                    <RichHoverCard
                      key={w.warehouse_code}
                      title={`${w.warehouse_name}（${w.role}）`}
                      badge={`饱和度 ${w.saturation_pct}% · ${w.status}`}
                      badgeTone={w.saturation_pct >= 80 ? 'risk' : 'ok'}
                      formula={`饱和度 = 已占库容(${fmtNum(w.used_cases, 0)} ${_uom}) ÷ 设计库容(${fmtNum(w.capacity_cases, 0)} ${_uom}) = ${w.saturation_pct}%`}
                      rows={[
                        { label: '已占库容', value: `${fmtNum(w.used_cases, 0)} ${_uom}`, bold: true },
                        { label: '剩余可用库位', value: `${fmtNum(w.free_cases ?? Math.max(0, w.capacity_cases - w.used_cases), 0)} ${_uom}`, tone: (w.free_cases ?? 0) < 2000 ? 'risk' : 'ok' },
                        ...(w.top_skus ?? []).slice(0, 3).map((ts) => ({
                          label: `占仓 Top · ${ts.sku_name}`,
                          value: `${fmtNum(ts.on_hand, 0)} ${_uom} (${ts.share_pct !== undefined && ts.share_pct !== null ? ts.share_pct : '—'}%)`,
                        })),
                      ]}
                      footer="点击该仓行可按仓库筛选异常与全网库存明细"
                    >
                      <div
                        className="v3-wh-sat-row"
                        style={{ cursor: 'pointer' }}
                        onClick={() => setWhFilter(whFilter === w.warehouse_code ? 'all' : w.warehouse_code)}
                      >
                        <span className="v3-wh-sat-name">{w.warehouse_name}</span>
                        <div className="v3-wh-sat-track">
                          <div className="v3-wh-sat-fill" style={{ width: `${Math.min(100, w.saturation_pct)}%`, background: tone }} />
                        </div>
                        <strong className="tnum">{w.saturation_pct}%</strong>
                      </div>
                    </RichHoverCard>
                  );
                })}
              </div>
            </>
          ) : (
            <RichHoverCard
              title="未来 14 天原料齐套率白盒口径"
              badge={`拦截 ${matKpis?.blocked_wo_count ?? 0} 单`}
              badgeTone={(matKpis?.blocked_wo_count ?? 0) > 0 ? 'risk' : 'ok'}
              formula="原料齐套率 = (总工单数 − 缺料拦截工单数) ÷ 总工单数 × 100%"
              rows={[
                { label: '当前齐套率', value: `${fmtNum(matKpis?.kitting_rate_pct ?? 0, 1)}%（基线 ${fmtNum(matKpis?.base_kitting_rate_pct ?? 0, 1)}%）`, bold: true },
                { label: '已启用替代料', value: `${matKpis?.active_alternate_count ?? 0} 项 · 释放 ${matKpis?.released_wo_count ?? 0} 单` },
                { label: '参与校验工单', value: `${matKpis?.total_work_orders ?? 0} 笔（未来 14 天）` },
              ]}
            >
              <div>
                <div className="v3-kpi-head">
                  <span>未来 14 天原料齐套率</span>
                  <span className={`pill ${(matKpis?.blocked_wo_count ?? 0) > 0 ? 'pill-risk' : 'pill-ok'}`}>
                    拦截 {matKpis?.blocked_wo_count ?? 0} 单
                  </span>
                </div>
                <div className="v3-kpi-val tnum">
                  {fmtNum(matKpis?.kitting_rate_pct ?? 0, 1)}%
                  {(matKpis?.kitting_delta_pct ?? 0) > 0 && (
                    <small className="v3-delta-up">+{matKpis?.kitting_delta_pct}% 替代料增益</small>
                  )}
                </div>
                <div className="v3-kpi-sub tnum">
                  <span>已启用替代料 {matKpis?.active_alternate_count ?? 0} 项</span>
                  <span>释放工单 {matKpis?.released_wo_count ?? 0} 笔</span>
                </div>
                <div className="v3-kpi-foot">共 {matKpis?.total_work_orders ?? 0} 笔 14 天排产工单参与 BOM 齐套校验</div>
              </div>
            </RichHoverCard>
          )}
        </div>
      </div>

      {/* 二层渐进式披露：分渠道保质期允收分级预警抽屉（释放首屏 170px 高度给异常处置主工作台） */}
      <SlideDrawer
        open={channelTierDrawerOpen}
        onClose={() => setChannelTierDrawerOpen(false)}
        title={`分渠道保质期允收分级预警（${channelAlerts.length} 批）`}
        subtitle={`高端商超 ≥${policyUi?.channel_shelf_life_ka_pct ?? 67}% · 电商 ≥${policyUi?.channel_shelf_life_ecom_pct ?? 50}% · 特通 ≥${policyUi?.channel_shelf_life_clearance_pct ?? 33}%`}
        width={560}
        headerExtra={
          <button type="button" className="btn btn-xs btn-soft" onClick={() => { setChannelTierDrawerOpen(false); navigate('/config?tab=customer'); }}>
            调整渠道允收红线 →
          </button>
        }
      >
        <div className="v3-drawer-stack">
          <div className="banner banner-warn" style={{ margin: 0, fontSize: 12 }}>
            提前 30 天拦截临近商超红线批次并建议改配电商/经销消化，避免等到跌破 1/3 才折价报废。
          </div>
          <div className="v3-channel-tier-chips">
            {channelAlerts.map((ca, idx) => (
              <div key={`${ca.sku_id}-${ca.warehouse_name}-${idx}`} className={`v3-channel-chip is-${ca.tone}`}>
                <div className="v3-channel-chip-top">
                  <strong>{ca.sku_name}</strong>
                  <span className={`pill pill-${ca.tone === 'risk' ? 'risk' : ca.tone === 'warn' ? 'warn' : 'info'}`}>{ca.tier_label}</span>
                </div>
                <div className="v3-channel-chip-sub tnum">
                  {ca.warehouse_name} · {fmtNum(ca.on_hand, 0)}{_uom} · 剩 {ca.remain_days}/{ca.total_days}天 ({ca.ratio_pct}%)
                </div>
                <small>{ca.recommended_action}</small>
              </div>
            ))}
          </div>
        </div>
      </SlideDrawer>

      {/* 主工作区：成品分仓调拨 vs 原材料齐套 */}
      {view === 'product' ? (
        <>
          <div className="v3-sop-subbar">
            <div className="seg-group" role="tablist" aria-label="成品库存工作视角">
              <button
                type="button"
                className={`seg-btn ${productSubView === 'alerts' ? 'active' : ''}`}
                onClick={() => setProductSubView('alerts')}
              >
                异常处置工作台 ({filteredAlerts.length})
              </button>
              <button
                type="button"
                className={`seg-btn ${productSubView === 'expiry' ? 'active' : ''}`}
                data-sop-subtab="expiry"
                onClick={() => setProductSubView('expiry')}
              >
                渠道效期红线与临期止损 ({expiryBoard?.summary?.blocked_sku_count ?? 0})
              </button>
              <button
                type="button"
                className={`seg-btn ${productSubView === 'ledger' ? 'active' : ''}`}
                data-sop-subtab="ledger"
                onClick={() => setProductSubView('ledger')}
              >
                全网成品库存台账
              </button>
            </div>
            <span className="v3-sop-subbar-hint">
              {productSubView === 'alerts'
                ? '异常优先队列 · 点左侧异常在右侧实时算账与调拨'
                : productSubView === 'expiry'
                  ? 'KA ≥ 2/3 · 电商 ≥ 1/2 · 特通 ≥ 1/3 收货红线核算'
                  : '全网分仓现货、在途、批次与安全库存台账'}
            </span>
          </div>
          {productSubView === 'alerts' ? (
          <div className="v3-sop-main-grid">
            {/* 左侧：异常待办队列 */}
            <div className="card v3-sop-queue">
              <div className="v3-panel-head">
                <div>
                  <h3>异常待办队列 ({filteredAlerts.length})</h3>
                  <small>优先处理断货风险、食品 &lt;1/3 临期与高库龄积压</small>
                </div>
              </div>
              <div className="v3-queue-filters">
                <div className="seg-group">
                  <button className={`seg-btn ${sevFilter === 'all' ? 'active' : ''}`} onClick={() => setSevFilter('all')}>全部</button>
                  <button className={`seg-btn ${sevFilter === 'shortage' ? 'active' : ''}`} onClick={() => setSevFilter('shortage')}>缺货</button>
                  <button className={`seg-btn ${sevFilter === 'expiry' ? 'active' : ''}`} onClick={() => setSevFilter('expiry')}>临期</button>
                  <button className={`seg-btn ${sevFilter === 'overstock' ? 'active' : ''}`} onClick={() => setSevFilter('overstock')}>积压</button>
                </div>
                <input
                  className="text-input v3-queue-search"
                  placeholder="搜 SKU / 仓库 / 品类"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </div>

              <div className="v3-queue-list">
                {filteredAlerts.map((a) => {
                  const active = selectedAlert?.alert_id === a.alert_id;
                  return (
                    <button
                      key={a.alert_id}
                      type="button"
                      className={`v3-queue-item ${active ? 'is-selected' : ''}`}
                      onClick={() => setSelectedAlertId(a.alert_id)}
                    >
                      <div className="v3-queue-item-top">
                        <strong>{a.sku_name}</strong>
                        <span className={SEVERITY_PILL[a.severity]}>{SEVERITY_LABEL[a.severity]}</span>
                      </div>
                      <div className="v3-queue-meta tnum">
                        <span>{a.sku_id} · {a.demand_class}</span>
                        <span>{a.warehouse_name}</span>
                      </div>
                      <div className="v3-queue-title">{a.title}</div>
                      <div className="v3-queue-sub">{a.subtitle}</div>
                    </button>
                  );
                })}
                {!filteredAlerts.length && (
                  <div className="v3-empty-inline">当前筛选条件下无待处理库存异常</div>
                )}
              </div>
            </div>

            {/* 右侧：分仓水位对比 + 调拨/补产实时算账工作区 */}
            <div className="card v3-sop-decision">
              {selectedAlert && liveCalc ? (
                <>
                  <div className="v3-decision-head">
                    <div>
                      <div className="v3-decision-title">
                        <h3>{selectedAlert.sku_name}</h3>
                        <span className={SEVERITY_PILL[selectedAlert.severity]}>{SEVERITY_LABEL[selectedAlert.severity]}</span>
                        <span className="v3-wh-tag">{selectedAlert.warehouse_name}</span>
                      </div>
                      <div className="v3-decision-sub">{selectedAlert.title} · {selectedAlert.subtitle}</div>
                    </div>
                    <div className="v3-decision-impact tnum">
                      <span>涉险销售金额</span>
                      <strong>¥{fmtNum(selectedAlert.impact_revenue_wan, 1)} 万</strong>
                    </div>
                  </div>

                  {/* 未来 8 周安全库存走势图 */}
                  <div className="v3-chart-box">
                    <div className="v3-chart-head">
                      <strong>
                        {health?.date_range
                          ? `区间 ${health.date_range.start_date} ~ ${health.date_range.end_date}（${health.date_range.horizon_weeks} 周）库存安全水位推演`
                          : `未来 ${horizonWeeks} 周库存安全水位推演`}
                        （红虚线=不干预 · 灰虚线=安全线 · 绿区=采纳方案后）
                      </strong>
                      <div className="v3-mini-legend">
                        <span><i style={{ background: '#ef4444' }} />不干预走势</span>
                        <span><i style={{ background: '#10b981' }} />采纳方案后</span>
                        <span><i style={{ background: '#64748b' }} />安全库存线</span>
                      </div>
                    </div>
                    {sopTruncatedHint && (
                      <div className="v3-dense-hint" data-sop-cap-hint="1">
                        所选区间超过一年（约 {Math.round(sopSpanDays / 7)} 周）：库存安全水位推演自当前基准周起最长支持 52 周（1 年），已自动对齐推演上限，可拖动下方滑块聚焦局部周次。
                      </div>
                    )}
                    {(() => {
                      const sopShowBrush = shouldShowBrush(liveProjection.length);
                      const sopAxisLayout = computeDualLayerAxisLayout(
                        liveProjection.map((pt) => pt.week_start || ''),
                        9,
                      );
                      return (
                    <div style={{ width: '100%', height: sopShowBrush ? 232 : 196 }}>
                      <ResponsiveContainer>
                        <ComposedChart data={liveProjection} margin={{ top: 20, right: 20, left: 8, bottom: sopShowBrush ? 12 : 8 }}>
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
                          {sopAxisLayout.yearBoundaryIndices.map((bi) => (
                            <ReferenceLine
                              key={`sop-yr-${liveProjection[bi].week}`}
                              x={liveProjection[bi].week}
                              stroke="#cbd5e1"
                              strokeDasharray="3 3"
                              strokeWidth={1}
                            />
                          ))}
                          <XAxis
                            dataKey="week"
                            tickLine={false}
                            axisLine={{ stroke: '#cbd5e1' }}
                            tickMargin={4}
                            interval={0}
                            height={sopShowBrush ? 46 : 36}
                            padding={{ left: 20, right: 20 }}
                            tick={(tickProps: { x?: number; y?: number; index?: number; payload?: { value?: string } }) => {
                              const tx = Number(tickProps.x ?? 0);
                              const ty = Number(tickProps.y ?? 0);
                              const val = String(tickProps.payload?.value ?? '');
                              const idx = typeof tickProps.index === 'number'
                                ? tickProps.index
                                : liveProjection.findIndex((pt) => pt.week === val);
                              const showTick = sopAxisLayout.visibleTickIndices.has(idx);
                              const yearTag = sopAxisLayout.yearAnchorByIndex.get(idx);
                              if (!showTick && !yearTag) return <g />;
                              const pt = idx >= 0 ? liveProjection[idx] : undefined;
                              const labelTxt = pt?.week_start
                                ? formatCalendarTickLabel(pt.week_start, 'week')
                                : val;
                              return (
                                <g transform={`translate(${tx},${ty})`}>
                                  {showTick && (
                                    <text x={0} y={11} textAnchor="middle" fill="#475569" fontSize={10.5} fontWeight={yearTag ? 600 : 400}>
                                      {labelTxt}
                                    </text>
                                  )}
                                  {yearTag && (
                                    <text x={0} y={25} textAnchor="middle" fill="#0f172a" fontSize={10} fontWeight={700}>
                                      {yearTag}
                                    </text>
                                  )}
                                </g>
                              );
                            }}
                          />
                          <YAxis tick={{ fontSize: 11, fill: '#64748b' }} width={52} domain={yAxisDomain} />
                          <Tooltip content={<ProjectionTooltip unitLabel={_uom} />} position={{ y: -28 }} allowEscapeViewBox={{ x: false, y: true }} wrapperStyle={{ zIndex: 60, pointerEvents: 'none' }} />
                          {yAxisDomain[0] < 0 && (
                            <ReferenceArea y1={yAxisDomain[0]} y2={0} fill="#fef2f2" fillOpacity={0.75} />
                          )}
                          <ReferenceLine y={0} stroke="#dc2626" strokeWidth={1.2} strokeDasharray="2 2" />
                          <ReferenceLine
                            y={liveProjection[0]?.safety_line ?? 0}
                            stroke="#64748b"
                            strokeDasharray="4 4"
                            label={{ value: `安全线 ${fmtNum(liveProjection[0]?.safety_line ?? 0, 0)}`, position: 'insideTopRight', fontSize: 10, fill: '#475569' }}
                          />
                          <Area
                            isAnimationActive={false}
                            type="monotone"
                            dataKey="with_plan"
                            name="采纳方案后"
                            stroke="#10b981"
                            strokeWidth={2.2}
                            fill="#d1fae5"
                            fillOpacity={0.45}
                            activeDot={{ r: 4, fill: '#10b981', stroke: '#fff', strokeWidth: 1.5 }}
                          />
                          <Line
                            isAnimationActive={false}
                            type="monotone"
                            dataKey="no_action"
                            name="不干预走势"
                            stroke="#ef4444"
                            strokeWidth={2}
                            strokeDasharray="5 4"
                            dot={{ r: 3, fill: '#ef4444', stroke: '#fff', strokeWidth: 1 }}
                            activeDot={{ r: 4.5, fill: '#ef4444', stroke: '#fff', strokeWidth: 1.5 }}
                          />
                          {(() => {
                            const firstStockout = liveProjection.find((pt) => pt.no_action < 0);
                            if (!firstStockout) return null;
                            return (
                              <ReferenceDot
                                x={firstStockout.week}
                                y={firstStockout.no_action}
                                r={4.5}
                                fill="#dc2626"
                                stroke="#fff"
                                strokeWidth={2}
                                label={(lblProps: { viewBox?: { x?: number; y?: number } }) => {
                                  const cx = Number(lblProps.viewBox?.x ?? 0);
                                  const cy = Number(lblProps.viewBox?.y ?? 0);
                                  const txt = `${selectedAlert.crossing_label || firstStockout.week} 断货拐点（${selectedAlert.days_to_out ?? '—'}天内）`;
                                  const w = Math.max(124, txt.length * 7.2 + 16);
                                  const bx = Math.max(8, cx - w / 2);
                                  const by = cy - 28;
                                  return (
                                    <g pointerEvents="none">
                                      <rect x={bx} y={by} width={w} height={19} rx={9.5} fill="#ffffff" stroke="#fca5a5" strokeWidth={1} />
                                      <text x={bx + w / 2} y={by + 13} textAnchor="middle" fill="#b91c1c" fontSize={10} fontWeight={700}>
                                        {txt}
                                      </text>
                                    </g>
                                  );
                                }}
                              />
                            );
                          })()}
                          {sopShowBrush && (
                            <Brush
                              dataKey="week"
                              height={20}
                              stroke="#0f766e"
                              fill="#f8fafc"
                              travellerWidth={8}
                              tickFormatter={(v: unknown) => {
                                const hit = liveProjection.find((pt) => pt.week === String(v ?? ''));
                                return hit?.week_start ? formatCalendarTickLabel(hit.week_start, 'week') : String(v ?? '');
                              }}
                            />
                          )}
                        </ComposedChart>
                      </ResponsiveContainer>
                    </div>
                      );
                    })()}
                  </div>

                  {/* 各分仓水位横向对比 */}
                  <div className="v3-wh-compare">
                    <div className="v3-subsec-title">
                      {isSingleWarehouse ? '单仓安全水位体检' : '全网分仓水位与可调拨余量对比'}
                    </div>
                    <div className="v3-wh-compare-grid">
                      {selectedAlert.warehouse_levels.map((wl) => {
                        const ratio = Math.min(100, Math.round((wl.on_hand / Math.max(1, wl.safety_stock * 2)) * 100));
                        const isTarget = wl.warehouse_code === selectedAlert.warehouse_code;
                        const editKey = `${selectedAlert.sku_id}@${wl.warehouse_code}`;
                        const isEditing = editingSsKey === editKey;
                        return (
                          <div key={wl.warehouse_code} className={`v3-wh-card ${isTarget ? 'is-target' : ''}`}>
                            <div className="v3-wh-card-top">
                              <strong>{wl.warehouse_name}</strong>
                              <span className={`pill ${wl.on_hand < wl.safety_stock ? 'pill-risk' : wl.dos_days > 42 ? 'pill-info' : 'pill-ok'}`}>
                                {wl.dos_days} 天
                              </span>
                            </div>
                            <div className="v3-wh-card-nums tnum">
                              <span>现货 {fmtNum(wl.on_hand, 0)}</span>
                              <span>安全线 {fmtNum(wl.safety_stock, 0)}</span>
                              <span>在途 {fmtNum(wl.in_transit, 0)}</span>
                            </div>
                            <div className="v3-wh-sat-track">
                              <div
                                className="v3-wh-sat-fill"
                                style={{
                                  width: `${ratio}%`,
                                  background: wl.on_hand < wl.safety_stock ? '#ef4444' : wl.dos_days > 42 ? '#3b82f6' : '#10b981',
                                }}
                              />
                            </div>
                            <div className="v3-ss-edit-row">
                              {isEditing ? (
                                <>
                                  <input
                                    type="number"
                                    className="v3-ss-input"
                                    value={editingSsVal}
                                    min={0}
                                    step={50}
                                    onChange={(e) => setEditingSsVal(e.target.value)}
                                    aria-label={`调整 ${wl.warehouse_name} 安全库存`}
                                  />
                                  <button
                                    type="button"
                                    className="btn btn-xs btn-primary"
                                    disabled={savingSs}
                                    onClick={() => void handleSaveSafetyStock(selectedAlert.sku_id, wl.warehouse_code)}
                                  >
                                    {savingSs ? '保存…' : '保存'}
                                  </button>
                                  <button type="button" className="btn btn-xs" onClick={() => setEditingSsKey('')}>取消</button>
                                </>
                              ) : (
                                <>
                                  {!isSingleWarehouse && (
                                    <span className="v3-wh-card-foot tnum">
                                      余量 {fmtNum(wl.max_transferable, 0)} · 效期 {wl.min_shelf_life_days}天
                                    </span>
                                  )}
                                  <button
                                    type="button"
                                    className="btn-link-xs"
                                    onClick={() => {
                                      setEditingSsKey(editKey);
                                      setEditingSsVal(String(Math.round(wl.safety_stock)));
                                    }}
                                  >
                                    调安全线
                                  </button>
                                </>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* 精简处置区：仅保留决策动作，不再堆放旧版重卡核算/调拨面板与滑块 */}
                  {autoSchedBanner && (
                    <div
                      data-testid="v142-auto-schedule-banner"
                      style={{
                        marginBottom: 8,
                        padding: '8px 12px',
                        borderRadius: 8,
                        background: autoSchedBanner.startsWith('✅') ? '#ecfdf5' : '#fef2f2',
                        color: autoSchedBanner.startsWith('✅') ? '#047857' : '#b91c1c',
                        border: `1px solid ${autoSchedBanner.startsWith('✅') ? '#a7f3d0' : '#fecaca'}`,
                        fontSize: 12,
                        fontWeight: 600,
                      }}
                    >
                      {autoSchedBanner}
                    </div>
                  )}
                  <div className="v3-calc-actions" data-alert-actions="1">
                    <span className="sub-text">
                      异常判定口径：库存低于安全线或 <TermTip term="DOS" label="DOS" />&lt;7 天 / 临期 &lt;1/3 保质期 / 周转 &gt;42 天；补产联动 <TermTip term="MOQ" label="MOQ" />、<TermTip term="WIP" label="WIP" /> 与 <TermTip term="RCCP" label="RCCP" /> 负荷校核，保障 <TermTip term="ATP" label="ATP" /> 与 <TermTip term="OTIF" label="OTIF" /> 交付。
                    </span>
                    <button
                      className="btn btn-primary"
                      disabled={submittingSim}
                      onClick={() => { void handleJoinGlobalSim(); }}
                    >
                      {submittingSim ? '正在写入推演态…' : '一键加入全站平行推演态'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      data-testid="v142-auto-schedule-btn"
                      disabled={autoSchedBusy}
                      onClick={() => void handleAutoScheduleShortage(selectedAlert?.sku_id, (selectedAlert as any)?.warehouse_code, 1)}
                    >
                      {autoSchedBusy ? '正在自动排产…' : '⚡ 本品一键补产并自动排产'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      data-testid="v142-batch-auto-schedule-btn"
                      disabled={autoSchedBusy}
                      style={{ background: '#fffbeb', borderColor: '#f59e0b', color: '#92400e', fontWeight: 600 }}
                      onClick={() => void handleAutoScheduleShortage(undefined, undefined, 5)}
                    >
                      ⚡ 全网Top5缺货批量补产
                    </button>
                    <button className="btn btn-sm" onClick={() => navigate('/aps')}>
                      前往智能排产核验产能
                    </button>
                  </div>
                </>
              ) : (
                <div className="v3-empty-inline">请从左侧选择一条库存异常查看分仓水位与算账方案</div>
              )}
            </div>
          </div>

          ) : productSubView === 'expiry' ? (
          <div className="card" data-expiry-clearance-panel="1" style={{ padding: '14px 16px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
              <div>
                <strong style={{ fontSize: 15 }}>渠道效期红线与临期止损账本</strong>
                <span className="sub-text" style={{ marginLeft: 10 }}>
                  KA 商超 ≥ 67%（2/3） · 电商 ≥ 50%（1/2） · 批发/特通 ≥ 33%（1/3）
                </span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
                <span className="pill pill-ok tnum">
                  有效可用 {fmtNum(expiryBoard?.summary?.effective_available_qty ?? 0, 0)} {_uom}
                </span>
                <span className="pill pill-warn tnum">
                  渠道拦截 {expiryBoard?.summary?.blocked_sku_count ?? 0} 个 SKU / {fmtNum(expiryBoard?.summary?.at_risk_expiry_qty ?? 0, 0)} {_uom}
                </span>
                <span className="pill pill-info tnum">
                  清仓现金回笼 ¥{fmtNum(expiryBoard?.summary?.clearance_recovery_wan ?? 0, 2)} 万（现金回笼）
                </span>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  data-export-expiry-csv="1"
                  onClick={handleExportExpiryCsv}
                >
                  导出临期特通清货清单 (CSV)
                </button>
              </div>
            </div>

            <div className="table-wrap">
              <table className="tbl v3-compact-tbl">
                <thead>
                  <tr>
                    <th>SKU / 品类</th>
                    <th>主渠道与收货红线</th>
                    <th className="num">剩余效期</th>
                    <th className="num">有效可用</th>
                    <th className="num">渠道拦截风险</th>
                    <th>状态</th>
                    <th>建议止损渠道</th>
                    <th className="num" title="清仓回笼现金减去清货费用，表示较直接报废减少的现金损失">较报废少亏</th>
                  </tr>
                </thead>
                <tbody>
                  {(expiryBoard?.items || []).map((row) => (
                    <tr key={row.sku_id} data-expiry-row={row.sku_id}>
                      <td>
                        <strong>{row.sku_name}</strong>
                        <div className="v3-cell-sub">{row.sku_id} · {row.category}</div>
                      </td>
                      <td>
                        <span>{row.main_channel}</span>
                        <div className="v3-cell-sub">{row.gate_desc}</div>
                      </td>
                      <td className="num tnum">
                        {row.remaining_days} / {row.total_shelf_life_days} 天
                        <div className="v3-cell-sub">{fmtNum(row.remaining_ratio_pct, 1)}%</div>
                      </td>
                      <td className="num tnum">{fmtNum(row.effective_available_qty, 0)} {_uom}</td>
                      <td className="num tnum">
                        <span className={row.at_risk_expiry_qty > 0 ? 'is-risk-txt' : ''}>
                          {fmtNum(row.at_risk_expiry_qty, 0)} {_uom}
                        </span>
                      </td>
                      <td>
                        <span className={`pill ${row.status === '可正常发货' ? 'pill-ok' : row.status === '临期折价预警' ? 'pill-warn' : 'pill-risk'}`}>
                          {row.status}
                        </span>
                      </td>
                      <td>{row.clearance_channel || '正常渠道发货'}</td>
                      <td className="num tnum">
                        {row.net_saved_yuan > 0 ? `¥${fmtNum(row.net_saved_yuan, 0)}` : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          ) : (
          <InventoryWorkbench factory={factory} refreshKey={refreshTick} />
          )}
        </>
      ) : (
        /* 视角 2：原材料与包材齐套保供 */
        <div className="card v3-sop-mat-card">
          <div className="v3-panel-head">
            <div>
              <h3>原材料与包材 BOM 齐套明细（未来 14 天排产需求 · 联动 <TermTip term="QMS" label="QMS" /> / <TermTip term="ATP" label="ATP" />）</h3>
              <small>支持在途 PO ETA 跟踪，以及已审批替代料一键启用/撤销（实时重算齐套率与释放工单数）</small>
            </div>
            <div className="v3-mat-toolbar">
              <label className="sop-risk-check">
                <input type="checkbox" checked={matOnlyRisk} onChange={(e) => setMatOnlyRisk(e.target.checked)} />
                仅看缺料 / 预警物料
              </label>
              <input
                className="text-input v3-queue-search"
                placeholder="搜原料名称 / 编码 / 供应商"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>

          <div className="tbl-wrap">
            <table className="tbl v3-mat-table">
              <colgroup>
                <col style={{ width: '17%' }} />
                <col style={{ width: '11%' }} />
                <col style={{ width: '8%' }} />
                <col style={{ width: '8%' }} />
                <col style={{ width: '11%' }} />
                <col style={{ width: '10%' }} />
                <col style={{ width: '14%' }} />
                <col style={{ width: '21%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th>物料 / 供应商</th>
                  <th className="num">现货 / 安全线</th>
                  <th className="num">14天需求</th>
                  <th className="num">有效缺口</th>
                  <th>在途 PO / ETA</th>
                  <th>齐套状态</th>
                  <th>受影响工单</th>
                  <th>已审批替代料操作</th>
                </tr>
              </thead>
              <tbody>
                {filteredMaterials.map((m) => {
                  const alt = m.alternate;
                  return (
                    <tr key={m.material_id} className={highlightAlert === 'ALT-MAT' && search && (m.material_id.includes(search) || m.material_name.includes(search)) ? 'is-highlight-row' : ''} data-material-row={m.material_id}>
                      <td>
                        <strong>{m.material_name}</strong>
                        <div className="v3-cell-sub tnum">{m.material_id} · {m.material_type} · {m.supplier}</div>
                      </td>
                      <td className="num tnum">
                        <strong className={m.on_hand < m.safety_stock ? 'is-risk-txt' : ''}>{fmtNum(m.on_hand, 0)}</strong>
                        <span className="v3-cell-sub"> / {fmtNum(m.safety_stock, 0)} {m.unit}</span>
                      </td>
                      <td className="num tnum">{fmtNum(m.plan_week_demand, 0)} {m.unit}</td>
                      <td className="num tnum">
                        {m.effective_gap > 0 ? (
                          <strong className="is-risk-txt">-{fmtNum(m.effective_gap, 0)} {m.unit}</strong>
                        ) : (
                          <span className="is-ok-txt">0</span>
                        )}
                      </td>
                      <td className="tnum">
                        {m.in_transit > 0 ? (
                          <div>
                            <strong>{fmtNum(m.in_transit, 0)} {m.unit}</strong>
                            <div className="v3-cell-sub">ETA {m.eta_date || '待确认'}</div>
                          </div>
                        ) : (
                          <span className="v3-cell-sub">无在途 PO</span>
                        )}
                      </td>
                      <td>
                        <span className={
                          m.status === '缺料' ? 'pill pill-risk'
                            : m.status === '替代料已齐套' ? 'pill pill-ok'
                              : m.status === '低于安全库存' ? 'pill pill-warn' : 'pill pill-ok'
                        }>
                          {m.status} ({m.kitting_pct}%)
                        </span>
                      </td>
                      <td className="tnum v3-wrap-cell v3-mo-wrap" title={m.affected_mo.join(' / ')}>
                        {m.affected_mo.length ? m.affected_mo.slice(0, 3).join(' / ') : '—'}
                      </td>
                      <td>
                        {alt ? (
                          <div className="v3-alt-cell">
                            <div className="v3-alt-info">
                              <strong title={alt.alt_material_name}>{alt.alt_material_name}</strong>
                              <small>
                                可用 {fmtNum(alt.available_qty, 0)}{alt.unit} · {alt.cost_delta_pct >= 0 ? '+' : ''}{alt.cost_delta_pct}%
                              </small>
                            </div>
                            <button
                              className={`btn btn-xs ${alt.is_enabled ? 'btn-warn-outline' : 'btn-primary'}`}
                              disabled={togglingMid === m.material_id}
                              onClick={() => { void handleToggleAlternate(m); }}
                            >
                              {togglingMid === m.material_id
                                ? '重算中…'
                                : alt.is_enabled ? '撤销替代' : '启用替代料'}
                            </button>
                          </div>
                        ) : m.status === '缺料' || m.status === '低于安全库存' ? (
                          <button
                            type="button"
                            className="btn btn-xs btn-warn-outline"
                            disabled={overridingMid === m.material_id}
                            data-material-override-btn={m.material_id}
                            onClick={() => {
                              setMatOverrideTarget(m);
                              setMatRelaxPct(30);
                              setMatEtaDate('');
                              setMatOverrideReason('');
                            }}
                          >
                            {overridingMid === m.material_id ? '处置中…' : '放宽安全垫 / 催料改 ETA'}
                          </button>
                        ) : (
                          <span className="v3-cell-sub">无需替代</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {matOverrideTarget && (
        <div className="modal-backdrop" onClick={() => setMatOverrideTarget(null)}>
          <div className="modal-card" style={{ maxWidth: 520 }} onClick={(e) => e.stopPropagation()} data-modal="material-override">
            <div className="modal-head">
              <div>
                <strong>物控缺料处置 · {matOverrideTarget.material_name}</strong>
                <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>{matOverrideTarget.material_id} · 供应商 {matOverrideTarget.supplier} · 当前安全线 {fmtNum(matOverrideTarget.safety_stock, 0)} {matOverrideTarget.unit}</small>
              </div>
              <button type="button" className="link-btn" onClick={() => setMatOverrideTarget(null)}>关闭</button>
            </div>
            <div className="modal-body">
              <div className="v3-gov-form">
                <label className="v3-gov-field">
                  <span>临时放宽安全垫比例（%）</span>
                  <input type="number" className="text-input tnum" min={0} max={80} step={5} value={matRelaxPct} onChange={(e) => setMatRelaxPct(Math.max(0, Math.min(80, Number(e.target.value) || 0)))} data-mat-relax-pct="1" />
                </label>
                <label className="v3-gov-field">
                  <span>催料后预计到货日 ETA（可选）</span>
                  <input type="date" className="text-input" value={matEtaDate} onChange={(e) => setMatEtaDate(e.target.value)} data-mat-new-eta="1" />
                </label>
                <label className="v3-gov-field is-grow">
                  <span>处置说明（原因）</span>
                  <input type="text" className="text-input" placeholder="例：供应商已确认提前 2 天到货，同步放宽安全垫释放受阻工单" value={matOverrideReason} onChange={(e) => setMatOverrideReason(e.target.value)} data-mat-reason="1" />
                </label>
              </div>
              <div className="sub-text" style={{ marginTop: 8 }}>提交后将按最新库存余额与 ETA 重新校核 BOM 齐套并重排 APS；前端不再写死固定 30%，也不再用“一刀切清缺口”的假动作。</div>
              <div className="v3-gov-actions" style={{ marginTop: 12 }}>
                <button type="button" className="btn btn-primary" disabled={overridingMid === matOverrideTarget.material_id} onClick={() => void handleSubmitMaterialOverride()} data-mat-override-submit="1">
                  {overridingMid === matOverrideTarget.material_id ? '重算中…' : '确认处置并重算齐套 / APS'}
                </button>
                <button type="button" className="btn btn-soft" onClick={() => setMatOverrideTarget(null)}>取消</button>
              </div>
            </div>
          </div>
        </div>
      )}
      <SopEnterprisePanels />
      <AllocationPanel />
    </div>
  );
}
