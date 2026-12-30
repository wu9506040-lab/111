import SopEnterprisePanels from '../components/SopEnterprisePanels';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { apiGet, apiPost, fmtNum, isAbortError } from '../api/client'; import { usePersistedFilter } from '../hooks/usePersistedFilter'; 
import { TermTip } from '../components/TermTip';
import TraceNumber from '../components/TraceNumber';
import { ModalShell } from '../components/Phase9Panels';
import PlanBranchDiffModal, { type PlanBranchDiffRecord } from '../components/PlanBranchDiffModal';
import { useAppContext, useUnitConfig } from '../store/AppContext';
import { downloadCsv } from '../utils/csv';

interface KittingJob {
  mo_id: string;
  sku_id: string;
  sku_name: string;
  line_code: string;
  plan_qty: number;
  due_date: string;
  kitting_status: string;
  shortage_material?: string;
  atp_unlock_date?: string;
  qms_quarantined_qty?: number;
  quarantine_qty?: number;
  item_code?: string;
  qms_quarantined_item?: string;
}

interface ExpiryRow {
  sku_id: string;
  sku_name: string;
  main_channel?: string;
  primary_channel?: string;
  remaining_days: number;
  remaining_ratio_pct?: number;
  shelf_life_days?: number;
  near_expiry_qty?: number;
  at_risk_expiry_qty?: number;
  total_shelf_life_days?: number;
  status: string;
  clearance_channel?: string;
  clearance_recovery_yuan?: number;
}

interface QmsLot {
  id?: number;
  hold_id?: string;
  lot_no?: string;
  batch_no?: string;
  item_name?: string;
  material_name?: string;
  sku_name?: string;
  qty?: number;
  quarantined_qty?: number;
  quarantine_qty?: number;
  unit?: string;
  item_code?: string;
  status: string;
  defect_reason?: string;
  reason?: string;
}

interface InventoryRow {
  sku_id: string;
  sku_name: string;
  warehouse?: string;
  on_hand: number;
  safety_stock: number;
  dos_days: number;
  status: string;
}

interface MaterialRiskRow {
  material_id: string;
  material_name: string;
  material_type?: string;
  unit?: string;
  on_hand?: number;
  usable_onhand?: number;
  in_transit?: number;
  in_transit_covered?: boolean;
  qms_quarantined_qty?: number;
  safety_stock?: number;
  shortage_qty?: number;
  required_qty?: number;
  raw_gap?: number;
  effective_gap?: number;
  true_effective_gap?: number;
  eta_date?: string;
  supplier?: string;
  status: string;
  truth_status?: string;
  qms_blocked_mos?: string[];
}

interface FefoAllocation {
  lot_id?: string;
  batch_no?: string;
  expire_date?: string;
  expiry_date?: string;
  remaining_days?: number;
  allocated_qty?: number;
  qty?: number;
}

interface FefoData {
  material_id?: string;
  required_qty?: number;
  allocated_total?: number;
  total_available?: number;
  shortage_qty?: number;
  allocations?: FefoAllocation[];
}

function lineNaturalOrder(code: string | null | undefined): number {
  const m = String(code || '').match(/\d+/);
  return m ? Number(m[0]) : 999;
}

function isJobQms(j: KittingJob): boolean {
  return Number(j.qms_quarantined_qty || 0) > 0;
}

interface MrpItemRow {
  material_id: string;
  material_name: string;
  supplier: string;
  unit: string;
  unit_cost: number;
  on_hand: number;
  in_transit: number;
  safety_stock: number;
  moq: number;
  lead_time_days: number;
  total_gross_req: number;
  min_ending_pab: number;
  net_shortage: number;
  suggested_order_qty: number;
  first_wave_qty?: number;
  first_wave_amount_yuan?: number;
  planned_orders?: Array<{ week: string; release_date: string; qty: number; est_amount_yuan: number; trigger: string }>;
  shortage_severity?: string;
  est_amount_yuan: number;
  need_by_date: string;
  order_release_date: string;
  urgency: string;
  impacted_orders: Array<{ mo_id: string; week: string; req_qty: number }>;
}

interface MrpPayload {
  as_of_date: string;
  horizon_days: number;
  scrap_pct: number;
  qa_hold_days: number;
  mo_count: number;
  planned_order_count: number;
  summary: {
    total_materials: number;
    need_order_count: number;
    hard_stockout_count?: number;
    safety_warn_count?: number;
    overdue_count: number;
    this_week_count: number;
    future_count: number;
    first_wave_spend_yuan?: number;
    total_est_spend_yuan: number;
    released_po_count: number;
  };
  items: MrpItemRow[];
  released_pos: Array<{
    po_id: string;
    material_id: string;
    material_name: string;
    supplier: string;
    order_qty: number;
    unit: string;
    est_amount: number;
    eta_date: string;
    status: string;
  }>;
}

interface DualSourceAlloc {
  supplier: string;
  role: string;
  qty: number;
  unit_cost: number;
  tier_label: string;
  spend_yuan: number;
  cap_util_pct: number;
  lead_time_days: number;
}

interface DualSourceItem {
  material_id: string;
  material_name: string;
  unit: string;
  first_wave_qty: number;
  primary_weekly_cap: number;
  dual_sourced: boolean;
  price_break_applied: boolean;
  tier_label: string;
  price_break_saving_yuan: number;
  dual_source_premium_yuan: number;
  base_spend_yuan: number;
  optimized_spend_yuan: number;
  allocations: DualSourceAlloc[];
}

interface DualSourcingPayload {
  is_blank: boolean;
  summary: {
    evaluated_materials: number;
    dual_sourced_count: number;
    price_break_count: number;
    base_wave_spend_yuan: number;
    optimized_wave_spend_yuan: number;
    net_procurement_saving_yuan: number;
    price_break_savings_yuan: number;
    dual_source_premium_yuan: number;
    capacity_overflow_mitigated_qty: number;
  };
  items: DualSourceItem[];
}

interface FefoTier {
  tier_code: string;
  tier_name: string;
  lot_count: number;
  qty: number;
  value_yuan: number;
  color: string;
}

interface FefoAllocationPayload {
  enabled: boolean;
  as_of_date?: string;
  summary: {
    total_lots: number;
    total_qty: number;
    fefo_urgent_lots: number;
    avoided_scrap_yuan: number;
  };
  tiers: FefoTier[];
  lots: Array<{
    lot_id: string;
    lot_no: string;
    sku_id: string;
    sku_name: string;
    warehouse_name: string;
    expire_date: string;
    remaining_days: number;
    remaining_pct: number;
    qty: number;
    tier_code: string;
    tier_name: string;
    dispatch_advice: string;
  }>;
}

const STOCK_PAGE_SIZE = 20;

export default function InventoryKittingPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { baseUom: _uom } = useUnitConfig();
  const { factory, refreshTick, refreshAll, pushToast, currentUser, platformCaps } = useAppContext();
  const hasShelfLife = Boolean(platformCaps?.capabilities?.cap_lot_lifecycle ?? true);
  const [jobs, setJobs] = useState<KittingJob[]>([]);
  const [expiryRows, setExpiryRows] = useState<ExpiryRow[]>([]);
  const [expirySummary, setExpirySummary] = useState<{ at_risk_qty?: number; clearance_recovery_wan?: number }>({});
  const [qmsLots, setQmsLots] = useState<QmsLot[]>([]);
  const [invRows, setInvRows] = useState<InventoryRow[]>([]);
  const [matRows, setMatRows] = useState<MaterialRiskRow[]>([]);
  const [truthSummary, setTruthSummary] = useState<{
    in_transit_covered_count: number;
    true_shortage_count: number;
    qms_blocked_mo_count: number;
    scheduled_kitted_eta_conflict_count: number;
    fefo_enabled: boolean;
  } | null>(null);
  const [stockPage, setStockPage] = useState(1);
  const [fefoOpen, setFefoOpen] = useState(false);
  const [fefoMatId, setFefoMatId] = useState('M-021');
  const [fefoLoading, setFefoLoading] = useState(false);
  const [fefoData, setFefoData] = useState<FefoData | null>(null);
  const [nearExpiryBranch, setNearExpiryBranch] = useState<PlanBranchDiffRecord | null>(null);
  const [scanBusy, setScanBusy] = useState(false);
  const [releasingHoldId, setReleasingHoldId] = useState('');
  const [loading, setLoading] = useState(true);
  const [skuSearch, setSkuSearch] = useState(() => searchParams.get('sku') || '');
  const [kitFilter, setKitFilter] = usePersistedFilter<'all' | 'shortage' | 'partial' | 'qms' | 'ok'>('inv_kit_filter', 'all'); const [invPane, setInvPane] = usePersistedFilter<'kitting' | 'materials'>('inv_main_pane', 'kitting'); const [subTabErr, setSubTabErr] = useState<string | null>(null);
  const [rightTab, setRightTab] = useState<'materials' | 'expiry' | 'qms' | 'lots' | 'stock' | 'mrp' | 'fefo'>(() => {
    const t = searchParams.get('tab');
    if (t === 'materials' || t === 'expiry' || t === 'qms' || t === 'lots' || t === 'stock' || t === 'mrp' || t === 'fefo') return t;
    return 'materials';
  });
  const [mrpData, setMrpData] = useState<MrpPayload | null>(null);
  const [mrpSubView, setMrpSubView] = useState<'waves' | 'dual'>('waves');
  const [dualData, setDualData] = useState<DualSourcingPayload | null>(null);
  const [mrpBusyId, setMrpBusyId] = useState<string>('');
  const [fefoAlloc, setFefoAlloc] = useState<FefoAllocationPayload | null>(null);

  useEffect(() => {
    const ac = new AbortController();
    const fq = encodeURIComponent(factory || 'all');
    apiGet<MrpPayload>(`/mrp/time-phased?factory=${fq}&horizon_days=30`, undefined, { signal: ac.signal })
      .then((res) => { if (!ac.signal.aborted) setMrpData(res || null); })
      .catch((e) => { if (!ac.signal.aborted && !isAbortError(e)) { setMrpData(null); setSubTabErr('时序 MRP 数据加载失败，请重试'); } });
    apiGet<DualSourcingPayload>(`/mrp/dual-sourcing?factory=${fq}&horizon_days=30`, undefined, { signal: ac.signal })
      .then((res) => { if (!ac.signal.aborted) setDualData(res || null); })
      .catch((e) => { if (!ac.signal.aborted && !isAbortError(e)) { setDualData(null); setSubTabErr('双源寻源数据加载失败，请重试'); } });
    apiGet<FefoAllocationPayload>(`/inventory/fefo-allocation?factory=${fq}&limit=80`, undefined, { signal: ac.signal })
      .then((res) => { if (!ac.signal.aborted) setFefoAlloc(res || null); })
      .catch((e) => { if (!ac.signal.aborted && !isAbortError(e)) { setFefoAlloc(null); setSubTabErr('FEFO 分货数据加载失败，请重试'); } });
    return () => ac.abort();
  }, [factory, refreshTick]);

  async function handleReleaseMrpPo(row: MrpItemRow) {
    setMrpBusyId(row.material_id);
    const waveQty = (row.first_wave_qty && row.first_wave_qty > 0) ? row.first_wave_qty : row.suggested_order_qty;
    try {
      await apiPost('/mrp/requisitions/release', {
        items: [{
          material_id: row.material_id,
          order_qty: waveQty,
          need_by_date: row.need_by_date,
          order_release_date: row.order_release_date,
          unit_cost: row.unit_cost,
          impacted_mos: row.impacted_orders.map((o) => o.mo_id).join(','),
        }],
        actor: currentUser?.display_name || '物控计划员',
      });
      pushToast('ok', `已下发首波采购单：${row.material_name} ${fmtNum(waveQty, 0)} ${row.unit}，已回写在途库存`);
      refreshAll();
    } catch (e: unknown) {
      pushToast('err', `下发采购单失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setMrpBusyId('');
    }
  }

  async function handleCancelMrpPo(poId: string) {
    setMrpBusyId(poId);
    try {
      await apiPost(`/mrp/requisitions/${encodeURIComponent(poId)}/cancel`, {
        actor: currentUser?.display_name || '物控计划员',
      });
      pushToast('ok', `已撤销采购单 ${poId} 并精确回滚在途库存`);
      refreshAll();
    } catch (e: unknown) {
      pushToast('err', `撤销失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setMrpBusyId('');
    }
  }

  useEffect(() => {
    const t = searchParams.get('tab');
    if (t === 'materials' || t === 'expiry' || t === 'qms' || t === 'lots' || t === 'stock' || t === 'mrp' || t === 'fefo') {
      setRightTab(t);
    }
    const skuParam = searchParams.get('sku');
    if (skuParam !== null) {
      setSkuSearch(skuParam);
      setStockPage(1);
    }
  }, [searchParams]);

  const openFefoPreview = async (materialId?: string) => {
    const defaultMat =
      materialId
      || matRows.find((m) => m.truth_status === '质检隔离拦截' || m.truth_status === '真缺料')?.material_id
      || matRows[0]?.material_id
      || 'M-021';
    setFefoMatId(defaultMat);
    setFefoOpen(true);
    setFefoLoading(true);
    try {
      const res = await apiGet<FefoData>(
        `/inventory-truth/fefo/${encodeURIComponent(defaultMat)}`,
        { required_qty: 100 },
      );
      setFefoData(res);
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '加载 FEFO 批次失败');
    } finally {
      setFefoLoading(false);
    }
  };

  const handleScanNearExpiry = async () => {
    setScanBusy(true);
    try {
      const res = await apiPost<{ branches?: PlanBranchDiffRecord[]; created_count?: number }>('/inventory-truth/near-expiry/scan', { factory });
      const firstBr = res?.branches?.[0];
      if (firstBr) {
        setNearExpiryBranch(firstBr);
      } else {
        pushToast('ok', '临期扫描完成：暂无触发处置门槛的临期批次');
      }
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '扫描临期批次失败');
    } finally {
      setScanBusy(false);
    }
  };

  const loadAll = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    try {
      const [apsRes, expRes, healthRes, matRes, truthRes] = await Promise.all([
        apiGet<{
          active_plan?: {
            items?: KittingJob[];
            enterprise_constraints?: {
              qms_quarantine?: { items?: QmsLot[]; lots?: QmsLot[] };
              qms_and_scrap?: { holds?: QmsLot[] };
            };
          };
        }>('/aps/overview', { factory, horizon_days: 14 }, { signal }),
        apiGet<{
          summary?: { near_expiry_total_qty?: number; at_risk_expiry_qty?: number; clearance_recovery_wan?: number };
          items?: ExpiryRow[];
          rows?: ExpiryRow[];
        }>('/sop/expiry-clearance', { factory }, { signal }).catch(() => ({})),
        apiGet<{
          products?: Array<{
            sku_id: string;
            sku_name: string;
            category?: string;
            on_hand?: number;
            stock_qty?: number;
            in_transit?: number;
            safety_stock?: number;
            avg_wk_demand?: number;
            forecast_qty?: number;
            dos_days?: number;
            status?: string;
          }>;
        }>('/sop/health', { factory }, { signal }).catch(() =>
          apiGet<{
            products?: Array<{
              sku_id: string;
              sku_name: string;
              category?: string;
              stock_qty?: number;
              in_transit?: number;
              safety_stock?: number;
              forecast_qty?: number;
            }>;
          }>('/sop/overview', { factory }, { signal }).catch(() => ({})),
        ),
        apiGet<{ materials?: MaterialRiskRow[] }>('/sop/materials-v3', { factory }, { signal }).catch(() => ({ materials: [] })),
        apiGet<{
          summary?: {
            in_transit_covered_count: number;
            true_shortage_count: number;
            qms_blocked_mo_count: number;
            scheduled_kitted_eta_conflict_count: number;
            fefo_enabled: boolean;
          };
        }>('/inventory-truth/kitting', { factory }, { signal }).catch(() => ({ summary: undefined })),
      ]);
      if (signal?.aborted) return;
      setMatRows(matRes?.materials || []);
      setTruthSummary(truthRes?.summary || null);
      setJobs(apsRes?.active_plan?.items || []);
      const exp = expRes as { summary?: { near_expiry_total_qty?: number; at_risk_expiry_qty?: number; clearance_recovery_wan?: number }; items?: ExpiryRow[]; rows?: ExpiryRow[] };
      const eItems = exp?.items || exp?.rows || [];
      setExpiryRows(eItems);
      setExpirySummary({
        at_risk_qty: exp?.summary?.at_risk_expiry_qty ?? exp?.summary?.near_expiry_total_qty ?? eItems.reduce((s, r) => s + Number(r.at_risk_expiry_qty ?? r.near_expiry_qty ?? 0), 0),
        clearance_recovery_wan: exp?.summary?.clearance_recovery_wan ?? eItems.reduce((s, r) => s + Number(r.clearance_recovery_yuan || 0), 0) / 10000,
      });
      const ec = apsRes?.active_plan?.enterprise_constraints;
      setQmsLots(ec?.qms_and_scrap?.holds || ec?.qms_quarantine?.items || ec?.qms_quarantine?.lots || []);
      const h = healthRes as {
        products?: Array<{
          sku_id: string;
          sku_name: string;
          category?: string;
          on_hand?: number;
          stock_qty?: number;
          in_transit?: number;
          safety_stock?: number;
          avg_wk_demand?: number;
          forecast_qty?: number;
          dos_days?: number;
          status?: string;
        }>;
      };
      const mappedStock: InventoryRow[] = (h?.products || []).map((pr) => {
        const stock = Number(pr.on_hand ?? pr.stock_qty ?? 0);
        const safety = Number(pr.safety_stock ?? 0);
        const fc4w = Number(pr.forecast_qty ?? (pr.avg_wk_demand ? pr.avg_wk_demand * 4 : 0));
        const dos = typeof pr.dos_days === 'number' && Number.isFinite(pr.dos_days)
          ? Number(pr.dos_days.toFixed(1))
          : (fc4w > 0 ? Number((stock / (fc4w / 28)).toFixed(1)) : 0);
        return {
          sku_id: pr.sku_id,
          sku_name: pr.sku_name,
          warehouse: '全网合计',
          on_hand: stock,
          safety_stock: safety,
          dos_days: dos,
          status: pr.status || (stock < safety ? '低于安全线' : '健康'),
        };
      });
      setInvRows(mappedStock); setStockPage(1);
    } catch (e: unknown) {
      if (!signal?.aborted && !isAbortError(e)) pushToast('err', `库存齐套数据加载失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally { if (!signal?.aborted) setLoading(false); }
  }, [factory, pushToast]);

  useEffect(() => { const ac = new AbortController(); void loadAll(ac.signal); return () => ac.abort(); }, [loadAll, refreshTick]);

  const handleReleaseQmsHold = async (lot: QmsLot) => {
    if (!lot.hold_id) return;
    setReleasingHoldId(lot.hold_id);
    try {
      await apiPost('/aps/qms/holds', {
        action: 'release',
        hold_id: lot.hold_id,
        reason: '库存齐套工作台复检合格放行',
        actor: currentUser.display_name,
      });
      pushToast('ok', `✅ 隔离单 ${lot.hold_id}（${lot.batch_no || lot.lot_no || ''}）已质检放行，关联工单齐套状态已更新`);
      refreshAll();
      await loadAll();
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '质检放行失败');
    } finally {
      setReleasingHoldId('');
    }
  };

  const kw = skuSearch.trim().toLowerCase();

  const shortageJobs = useMemo(
    () => jobs.filter((j) => String(j.kitting_status || '').includes('缺') || Boolean(j.shortage_material)),
    [jobs],
  );
  const partialJobs = useMemo(
    () => jobs.filter((j) => !String(j.kitting_status || '').includes('缺') && !Boolean(j.shortage_material) && String(j.kitting_status || '').includes('部分')),
    [jobs],
  );
  const qmsJobs = useMemo(() => jobs.filter(isJobQms), [jobs]);
  const fullKittedJobs = useMemo(
    () => jobs.filter((j) => String(j.kitting_status || '') === '齐套' && !isJobQms(j) && !Boolean(j.shortage_material)),
    [jobs],
  );
  const kittingRate = useMemo<number | null>(() => {
    if (!jobs.length) return null;
    // 严格按显式「齐套」且无 QMS 隔离/缺料计齐套率，空集合返回 null（绝不虚构 100%）
    return (fullKittedJobs.length / jobs.length) * 100;
  }, [jobs, fullKittedJobs]);

  const filteredJobs = useMemo(() => {
    const base = kitFilter === 'shortage'
      ? shortageJobs
      : kitFilter === 'partial'
        ? partialJobs
        : kitFilter === 'qms'
          ? qmsJobs
          : kitFilter === 'ok'
            ? fullKittedJobs
            : jobs;
    const searched = kw
      ? base.filter((j) => `${j.mo_id} ${j.sku_id} ${j.sku_name} ${j.line_code}`.toLowerCase().includes(kw))
      : base;
    return [...searched].sort((a, b) => {
      const la = lineNaturalOrder(a.line_code);
      const lb = lineNaturalOrder(b.line_code);
      if (la !== lb) return la - lb;
      return String(a.due_date || '').localeCompare(String(b.due_date || '')) || String(a.mo_id || '').localeCompare(String(b.mo_id || ''));
    });
  }, [jobs, shortageJobs, partialJobs, qmsJobs, fullKittedJobs, kitFilter, kw]);

  const activeQms = useMemo(
    () => qmsLots.filter((l) => String(l.status || '').toUpperCase().includes('QUARANTIN') || String(l.status || '').includes('隔离')),
    [qmsLots],
  );

  // WP-05 真相层原料分类（消除同屏上下打架）
  const trueShortageMaterials = useMemo(
    () => matRows.filter((m) => (m.truth_status === '真缺料' || m.truth_status === '质检隔离拦截') && Number(m.true_effective_gap ?? m.effective_gap ?? 0) > 0),
    [matRows],
  );
  const inTransitCoveredMaterials = useMemo(
    () => matRows.filter((m) => m.truth_status === '在途已覆盖' || Boolean(m.in_transit_covered)),
    [matRows],
  );
  const lowSafetyMaterials = useMemo(
    () => matRows.filter((m) => (m.truth_status || m.status) === '低于安全库存'),
    [matRows],
  );
  const riskMaterials = useMemo(() => {
    const base = matRows.filter((m) => (m.truth_status || m.status) !== '齐套充足');
    return kw ? base.filter((m) => `${m.material_id} ${m.material_name} ${m.supplier || ''}`.toLowerCase().includes(kw)) : base;
  }, [matRows, kw]);

  const filteredExpiryRows = useMemo(
    () => (kw ? expiryRows.filter((r) => `${r.sku_id} ${r.sku_name} ${r.main_channel || r.primary_channel || ''}`.toLowerCase().includes(kw)) : expiryRows),
    [expiryRows, kw],
  );

  const filteredInvRows = useMemo(
    () => (kw ? invRows.filter((r) => `${r.sku_id} ${r.sku_name} ${r.warehouse || ''}`.toLowerCase().includes(kw)) : invRows),
    [invRows, kw],
  );

  const totalStockPages = Math.max(1, Math.ceil(filteredInvRows.length / STOCK_PAGE_SIZE));
  const pagedInvRows = useMemo(() => {
    const safePage = Math.min(Math.max(1, stockPage), totalStockPages);
    const start = (safePage - 1) * STOCK_PAGE_SIZE;
    return filteredInvRows.slice(start, start + STOCK_PAGE_SIZE);
  }, [filteredInvRows, stockPage, totalStockPages]);

  const handleExportCsv = () => {
    const stamp = new Date().toISOString().slice(0, 10);
    if (rightTab === 'materials') {
      const rows: (string | number)[][] = [
        ['物料编码', '物料名称', '供应商', '在库', '可用现货', 'QMS隔离量', '在途PO', '安全库存', '真实缺口', '真相状态', 'ETA'],
        ...riskMaterials.map((m) => [
          m.material_id, m.material_name, m.supplier || '', m.on_hand ?? '', m.usable_onhand ?? '',
          m.qms_quarantined_qty ?? 0, m.in_transit ?? 0, m.safety_stock ?? 0,
          m.true_effective_gap ?? m.effective_gap ?? 0, m.truth_status || m.status, m.eta_date || '',
        ]),
      ];
      downloadCsv(rows, `库存齐套-风险原料-${stamp}.csv`);
      pushToast('ok', `已导出 ${riskMaterials.length} 条原料齐套真相清单`);
      return;
    }
    const rows: (string | number)[][] = [
      ['工单号', 'SKU编码', '商品名称', '产线', `计划量(${_uom})`, '交期', '齐套状态', 'QMS隔离量', '在途解锁'],
      ...filteredJobs.map((j) => [
        j.mo_id, j.sku_id, j.sku_name, j.line_code, Math.round(j.plan_qty), j.due_date,
        isJobQms(j) && !String(j.kitting_status || '').includes('缺') ? '质检隔离拦截' : (j.kitting_status || '待校验'),
        Math.round(Number(j.qms_quarantined_qty || 0)), j.atp_unlock_date || '',
      ]),
    ];
    downloadCsv(rows, `库存齐套-工单监控-${stamp}.csv`);
    pushToast('ok', `已导出 ${filteredJobs.length} 条工单齐套监控记录`);
  };

  if (loading && jobs.length === 0) {
    return <div className="banner banner-info">正在汇总工单齐套、成品库存与质检隔离数据...</div>;
  }

  return (
    <div className="v136-page" data-page-id="inventory">
      <div className="v136-toolbar">
        <div className="v136-toolbar-left">
          <span className="v136-page-badge">库存齐套 · 物料<TermTip term="ATP" label="可承诺库存" /> + {hasShelfLife ? '效期红线' : '库龄管控'} + <TermTip term="QMS" label="质检放行" /></span>
          <span className="v136-toolbar-sub">一屏核查工单齐套率、{hasShelfLife ? '临期' : '呆滞'}涉险销售金额与质检放行状态</span>
        </div>
        <div className="v136-toolbar-right">
          <input
            type="text"
            value={skuSearch}
            onChange={(e) => { setSkuSearch(e.target.value); setStockPage(1); }}
            placeholder="搜 SKU / 工单 / 原料…"
            style={{ height: 28, padding: '0 8px', fontSize: 12, borderRadius: 6, border: '1px solid #d1d5db', width: 168 }}
          />
          {skuSearch && (
            <button type="button" className="btn btn-xs btn-soft" onClick={() => { setSkuSearch(''); setStockPage(1); }}>
              清除
            </button>
          )}
          <button type="button" className="btn btn-sm" onClick={handleExportCsv}>
            导出 CSV
          </button>
          <button type="button" className="btn btn-sm" onClick={() => navigate('/sop')}>
            查看产销平衡
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => navigate('/aps')}>
            去排程处理缺料/质检 →
          </button>
        </div>
      </div>

      {truthSummary && (
        <div
          data-testid="v15-kitting-truth-strip"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            flexWrap: 'wrap',
            padding: '6px 12px',
            marginBottom: 8,
            borderRadius: 8,
            background: '#f8fafc',
            border: '1px solid #e2e8f0',
            fontSize: 12,
            color: '#334155',
          }}
        >
          <strong>运行时真值齐套核验：</strong>
          <TraceNumber traceRef="kitting:all:main">
            <span className="pill pill-ok">在途覆盖 {truthSummary.in_transit_covered_count} 项</span>
          </TraceNumber>
          <TraceNumber traceRef="kitting:all:main">
            <span className={`pill ${truthSummary.true_shortage_count > 0 ? 'pill-warn' : 'pill-ok'}`}>真缺料 {truthSummary.true_shortage_count} 项</span>
          </TraceNumber>
          <span className={`pill ${truthSummary.qms_blocked_mo_count > 0 ? 'pill-err' : 'pill-ok'}`}>质检隔离拦截 {truthSummary.qms_blocked_mo_count} 单</span>
          <span className={`pill ${truthSummary.scheduled_kitted_eta_conflict_count === 0 ? 'pill-ok' : 'pill-err'}`}>
            ETA 冲突 {truthSummary.scheduled_kitted_eta_conflict_count} 单
          </span>
          {truthSummary.fefo_enabled && hasShelfLife && <span className="pill pill-info">原料先到期先领已启用</span>}
          <button type="button" className="btn btn-sm" style={{ marginLeft: 'auto', fontSize: 11.5 }} onClick={() => void openFefoPreview()}>
            查看批次明细
          </button>
          <button type="button" className="btn btn-sm btn-primary" style={{ fontSize: 11.5 }} disabled={scanBusy} onClick={() => void handleScanNearExpiry()}>
            {scanBusy ? '扫描中…' : (hasShelfLife ? '扫描临期处置分支' : '扫描呆滞处置分支')}
          </button>
        </div>
      )}

      <section className="v136-kpi-grid-4">
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">14 天工单物料齐套率</div>
          <div className="v136-kpi-val tnum" style={{ color: kittingRate == null ? '#64748b' : kittingRate >= 95 ? '#15803d' : '#b45309' }}>
            <TraceNumber traceRef="kitting_rate:all:main" title="点击查看 14 天完全齐套率白盒公式">
              {kittingRate == null ? '—' : `${fmtNum(kittingRate, 1)}%`}
            </TraceNumber>
          </div>
          <div className="v136-kpi-sub">完全齐套 {fullKittedJobs.length} · 部分齐套 {partialJobs.length} · 缺料 {shortageJobs.length}{jobs.length > fullKittedJobs.length + partialJobs.length + shortageJobs.length ? ` · 质检隔离 ${jobs.length - fullKittedJobs.length - partialJobs.length - shortageJobs.length}` : ''} / 共 {jobs.length} 笔</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">缺料工单 / 真实缺料原料</div>
          <div className="v136-kpi-val tnum" style={{ color: shortageJobs.length > 0 || trueShortageMaterials.length > 0 ? '#dc2626' : '#15803d' }}>
            <TraceNumber traceRef="kitting:all:main" title="点击查看扣在途与质检隔离的真实齐套链">
              {shortageJobs.length} 笔工单 · {trueShortageMaterials.length} 种真缺料
            </TraceNumber>
          </div>
          <div className="v136-kpi-sub">
            在途已覆盖 {inTransitCoveredMaterials.length} 种（消假缺料） · 低于安全线 {lowSafetyMaterials.length} 种 / 共 {matRows.length} 种
          </div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">{hasShelfLife ? '临期效期预警 / 清仓回笼' : '库龄呆滞预警 / 折价回笼'}</div>
          <div className="v136-kpi-val tnum" style={{ color: Number(expirySummary.at_risk_qty || 0) > 0 ? '#b45309' : '#15803d' }}>
            {fmtNum(expirySummary.at_risk_qty ?? 0)} {_uom} · ¥{fmtNum(expirySummary.clearance_recovery_wan ?? 0, 1)} 万
          </div>
          <div className="v136-kpi-sub">{hasShelfLife ? '按 KA 2/3 拒收线核算（与总览/产销页 1/3 物理临期互补）' : '按客户出货库龄准入线核算呆滞风险'}</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label"><TermTip term="QMS" label="质检放行" /> 隔离批次</div>
          <div className="v136-kpi-val tnum" style={{ color: activeQms.length > 0 ? '#b91c1c' : '#15803d' }}>
            {activeQms.length} 批
          </div>
          <div className="v136-kpi-sub">在控隔离 {activeQms.length} 批 · 关联工单 {qmsJobs.length} 笔（放行后即刻回补）</div>
        </div>
      </section>

      <div className="decision-summary-bar" style={{ marginBottom: 8 }}>
        <div className="segmented" role="tablist" aria-label="库存与齐套主视图"><button type="button" className={invPane === 'kitting' ? 'active' : ''} onClick={() => setInvPane('kitting')}>工单物料齐套监控（{filteredJobs.length}）</button><button type="button" className={invPane === 'materials' ? 'active' : ''} onClick={() => setInvPane('materials')}>物料风险 / 临期 / 质检 / MRP / FEFO</button></div>
        {subTabErr && <span className="pill-err" style={{ cursor: 'pointer' }} onClick={() => { setSubTabErr(null); refreshAll(); }}>{subTabErr}（点击重试）</span>}
      </div>
      <section className="v136-split-grid inv-single-pane" style={{ gridTemplateColumns: '1fr' }}>
        <div className="v136-card" style={{ display: invPane === 'kitting' ? undefined : 'none' }}>
          <div className="v136-card-head">
            <h3>工单物料齐套监控（{filteredJobs.length} 笔）</h3>
            <div className="seg-group">
              {(['all', 'shortage', 'partial', 'qms', 'ok'] as const).map((k) => (
                <button key={k} type="button" className={`seg-btn ${kitFilter === k ? 'active' : ''}`} onClick={() => setKitFilter(k)}>
                  {k === 'all'
                    ? '全部'
                    : k === 'shortage'
                      ? `缺料(${shortageJobs.length})`
                      : k === 'partial'
                        ? `部分(${partialJobs.length})`
                        : k === 'qms'
                          ? `质检隔离(${qmsJobs.length})`
                          : `齐套(${fullKittedJobs.length})`}
                </button>
              ))}
            </div>
          </div>
          <div className="v136-card-scroll" style={{ overflowX: 'auto' }}>
            <table className="v136-table">
              <thead>
                <tr>
                  <th>工单号</th>
                  <th>商品 / 产线</th>
                  <th className="num" style={{ whiteSpace: 'nowrap' }}>计划量</th>
                  <th style={{ whiteSpace: 'nowrap' }}>交期</th>
                  <th>齐套状态</th>
                  <th>在途解锁 (<TermTip term="ATP" label="ATP" />) / <TermTip term="QMS" label="QMS" /></th>
                </tr>
              </thead>
              <tbody>
                {filteredJobs.map((j) => {
                  const qmsHeld = isJobQms(j);
                  const isShort = String(j.kitting_status || '').includes('缺') || Boolean(j.shortage_material) || qmsHeld;
                  const isPartial = !isShort && String(j.kitting_status || '').includes('部分');
                  const statusLabel = qmsHeld && !String(j.kitting_status || '').includes('缺')
                    ? '质检隔离拦截'
                    : (j.kitting_status || '待校验');
                  return (
                    <tr key={j.mo_id}>
                      <td className="tnum" style={{ fontWeight: 600 }}>
                        <TraceNumber traceRef={`kitting:${j.mo_id}:main`} title="点击查看该工单齐套与 QMS 拦截明细">
                          <span>{j.mo_id}</span>
                        </TraceNumber>
                      </td>
                      <td>
                        <div style={{ fontWeight: 500 }}>{j.sku_name}</div>
                        <div style={{ fontSize: 11, color: '#64748b' }}>{j.line_code} · {j.sku_id}</div>
                      </td>
                      <td className="num tnum" style={{ whiteSpace: 'nowrap' }}>{fmtNum(j.plan_qty)}</td>
                      <td className="tnum" style={{ fontSize: 11.5, whiteSpace: 'nowrap' }}>{String(j.due_date || '').slice(5)}</td>
                      <td>
                        <span className={`v136-status ${isShort ? 'is-risk' : isPartial ? 'is-warn' : 'is-ok'}`}>{statusLabel}</span>
                      </td>
                      <td style={{ fontSize: 11.5, color: '#475569' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                          <span>
                            {qmsHeld
                              ? `质检隔离 ${fmtNum(j.qms_quarantined_qty)} (${j.qms_quarantined_item || ''})`
                              : j.atp_unlock_date
                                ? `ATP ${j.atp_unlock_date}`
                                : '正常可用'}
                          </span>
                          <button
                            type="button"
                            className="btn btn-xs btn-ghost"
                            style={{ flexShrink: 0 }}
                            onClick={() => navigate(`/aps?mo=${encodeURIComponent(j.mo_id)}&line=${encodeURIComponent(j.line_code)}`)}
                          >
                            排程 →
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {filteredJobs.length === 0 && (
                  <tr><td colSpan={6} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>当前筛选条件下无匹配工单</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="v136-card" style={{ display: invPane === 'materials' ? undefined : 'none' }}>
          <div className="v136-card-head" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
            <h3 style={{ margin: 0, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
              原料缺料 / {hasShelfLife ? '效期红线' : '库龄管控'} / 质检放行 / 时序 MRP{fefoAlloc?.enabled !== false ? ' / FEFO 分货' : ''}
            </h3>
            <div className="seg-group" style={{ flexWrap: 'wrap', gap: 4 }}>
              <button type="button" className={`seg-btn ${rightTab === 'materials' ? 'active' : ''}`} onClick={() => setRightTab('materials')}>
                风险原料 ({riskMaterials.length})
              </button>
              <button type="button" className={`seg-btn ${rightTab === 'expiry' ? 'active' : ''}`} onClick={() => setRightTab('expiry')}>
                {hasShelfLife ? '临期' : '呆滞'} ({filteredExpiryRows.length})
              </button>
              <button type="button" className={`seg-btn ${rightTab === 'qms' ? 'active' : ''}`} onClick={() => setRightTab('qms')}>
                质检 ({qmsLots.length})
              </button>
              <button type="button" className={`seg-btn ${rightTab === 'lots' ? 'active' : ''}`} data-inv-tab="lots" onClick={() => setRightTab('lots')}>
                放行门禁
              </button>
              <button type="button" className={`seg-btn ${rightTab === 'stock' ? 'active' : ''}`} onClick={() => setRightTab('stock')}>
                成品 ({filteredInvRows.length})
              </button>
              <button type="button" className={`seg-btn ${rightTab === 'mrp' ? 'active' : ''}`} data-inv-tab="mrp" onClick={() => setRightTab('mrp')}>
                时序MRP ({mrpData?.summary.need_order_count ?? 0})
              </button>
              {fefoAlloc?.enabled !== false && (
                <button type="button" className={`seg-btn ${rightTab === 'fefo' ? 'active' : ''}`} data-inv-tab="fefo" onClick={() => setRightTab('fefo')}>
                  FEFO分货 ({fefoAlloc?.summary.total_lots ?? 0})
                </button>
              )}
            </div>
          </div>
          <div className="v136-card-scroll" style={{ overflowX: 'auto' }}>
            {rightTab === 'materials' && (
              <table className="v136-table">
                <thead>
                  <tr>
                    <th style={{ whiteSpace: 'nowrap' }}>原料 / 供应商</th>
                    <th className="num" style={{ whiteSpace: 'nowrap' }}>在库 / 在途</th>
                    <th className="num" style={{ whiteSpace: 'nowrap' }}>安全库存</th>
                    <th className="num" style={{ whiteSpace: 'nowrap' }}>真实净缺口</th>
                    <th style={{ whiteSpace: 'nowrap' }}>真相状态</th>
                    <th style={{ whiteSpace: 'nowrap' }}>先到期先出 / 处置</th>
                  </tr>
                </thead>
                <tbody>
                  {riskMaterials.map((m) => {
                    const truthSt = m.truth_status || m.status;
                    const trueGap = Number(m.true_effective_gap ?? m.effective_gap ?? m.shortage_qty ?? 0);
                    const qmsQty = Number(m.qms_quarantined_qty || 0);
                    const badgeCls = truthSt === '质检隔离拦截' || truthSt === '真缺料' || truthSt === '缺料'
                      ? 'is-risk'
                      : truthSt === '低于安全库存'
                        ? 'is-warn'
                        : 'is-ok';
                    return (
                      <tr key={m.material_id}>
                        <td>
                          <div style={{ fontWeight: 500 }}>{m.material_name}</div>
                          <div style={{ fontSize: 11, color: '#64748b' }}>{m.material_id} · {m.supplier || m.material_type || '原料'}</div>
                        </td>
                        <td className="num tnum">
                          {fmtNum(m.on_hand ?? 0)} / {fmtNum(m.in_transit ?? 0)} {m.unit || ''}
                        </td>
                        <td className="num tnum">{fmtNum(m.safety_stock ?? 0)} {m.unit || ''}</td>
                        <td className="num tnum" style={{ color: trueGap > 0 ? '#dc2626' : m.in_transit_covered ? '#1d4ed8' : '#64748b', fontWeight: 600 }}>
                          {trueGap > 0 ? `-${fmtNum(trueGap)} ${m.unit || ''}` : m.in_transit_covered ? '0（在途覆盖）' : '—'}
                        </td>
                        <td>
                          {truthSt === '在途已覆盖' ? (
                            <span className="pill pill-info">{truthSt}</span>
                          ) : (
                            <span className={`v136-status ${badgeCls}`}>{truthSt}</span>
                          )}
                          {qmsQty > 0 && (
                            <div style={{ fontSize: 10.5, color: '#7c3aed', fontWeight: 600, marginTop: 2 }}>
                              质检隔离 {fmtNum(qmsQty)} {m.unit || ''}
                            </div>
                          )}
                        </td>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          <div style={{ display: 'inline-flex', gap: 4 }}>
                            <button
                              type="button"
                              className="btn btn-xs btn-ghost"
                              onClick={() => void openFefoPreview(m.material_id)}
                            >
                              FEFO
                            </button>
                            <button
                              type="button"
                              className="btn btn-xs btn-soft"
                              onClick={() => navigate(`/sop?tab=material&material=${encodeURIComponent(m.material_id)}`)}
                            >
                              {m.eta_date ? `ETA ${m.eta_date.slice(5)} · ` : ''}替代/催料 →
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                  {riskMaterials.length === 0 && (
                    <tr><td colSpan={6} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>当前全部 {matRows.length} 种原料齐套充足</td></tr>
                  )}
                </tbody>
              </table>
            )}

            {rightTab === 'expiry' && (
              <table className="v136-table">
                <thead>
                  <tr>
                    <th>商品 / 主渠道</th>
                    <th className="num">剩余效期</th>
                    <th className="num">临期量({_uom})</th>
                    <th className="num">清仓回笼</th>
                    <th>状态 / 止损渠道</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredExpiryRows.map((r, i) => (
                    <tr key={`${r.sku_id}-${i}`}>
                      <td>
                        <div style={{ fontWeight: 500 }}>{r.sku_name}</div>
                        <div style={{ fontSize: 11, color: '#64748b' }}>{r.sku_id} · {r.main_channel || r.primary_channel || '全渠道'}</div>
                      </td>
                      <td className="num tnum">
                        {r.remaining_days}/{r.total_shelf_life_days ?? r.shelf_life_days ?? 180}天
                        {r.remaining_ratio_pct != null && (
                          <div style={{ fontSize: 10.5, color: '#64748b' }}>{fmtNum(r.remaining_ratio_pct, 1)}%</div>
                        )}
                      </td>
                      <td className="num tnum">{fmtNum(r.at_risk_expiry_qty ?? r.near_expiry_qty ?? 0)}</td>
                      <td className="num tnum">¥{fmtNum(r.clearance_recovery_yuan ?? 0)}</td>
                      <td>
                        <span className={`v136-status ${Number(r.at_risk_expiry_qty ?? r.near_expiry_qty ?? 0) > 0 ? 'is-warn' : 'is-ok'}`}>{r.status || '监控'}</span>
                        {r.clearance_channel && (
                          <div style={{ fontSize: 10.5, color: '#64748b', marginTop: 2 }}>{r.clearance_channel}</div>
                        )}
                      </td>
                    </tr>
                  ))}
                  {filteredExpiryRows.length === 0 && (
                    <tr><td colSpan={5} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>当前无临期超红线 SKU</td></tr>
                  )}
                </tbody>
              </table>
            )}

            {rightTab === 'qms' && (
              <table className="v136-table">
                <thead>
                  <tr>
                    <th>隔离批次</th>
                    <th>物料 / 成品</th>
                    <th className="num">数量</th>
                    <th>状态</th>
                    <th>原因</th>
                    <th style={{ textAlign: 'right' }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {qmsLots.map((l, idx) => {
                    const isQuar = String(l.status || '').toUpperCase().includes('QUARANTIN') || String(l.status || '').includes('隔离');
                    return (
                      <tr key={String(l.hold_id || l.lot_no || l.batch_no || l.id || idx)}>
                        <td className="tnum" style={{ fontWeight: 600 }}>{l.lot_no || l.batch_no || l.hold_id || `LOT-${idx + 1}`}</td>
                        <td>{l.item_name || l.material_name || l.sku_name || l.item_code || '待检物料'}</td>
                        <td className="num tnum">{fmtNum(l.quarantine_qty ?? l.qty ?? l.quarantined_qty ?? 0)} {l.unit || ''}</td>
                        <td>
                          <span className={`v136-status ${isQuar ? 'is-risk' : 'is-ok'}`}>{isQuar ? '质检隔离中' : String(l.status || '').toUpperCase().includes('RELEASE') ? '已复检放行' : String(l.status || '').toUpperCase().includes('SCRAP') ? '已判废' : l.status}</span>
                        </td>
                        <td style={{ fontSize: 11.5, color: '#475569' }}>{l.defect_reason || l.reason || '质检复检中'}</td>
                        <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                          {isQuar && l.hold_id ? (
                            <button
                              type="button"
                              className="btn btn-xs btn-primary"
                              disabled={releasingHoldId === l.hold_id}
                              onClick={() => void handleReleaseQmsHold(l)}
                            >
                              {releasingHoldId === l.hold_id ? '放行中…' : '✅ 质检放行'}
                            </button>
                          ) : (
                            <span style={{ fontSize: 11.5, color: '#64748b' }}>已处理</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {qmsLots.length === 0 && (
                    <tr><td colSpan={6} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>暂无质检隔离记录</td></tr>
                  )}
                </tbody>
              </table>
            )}

            {rightTab === 'lots' && (
              <div style={{ padding: 6 }} data-inv-lots-panel="1">
                <SopEnterprisePanels mode="lots" />
              </div>
            )}

            {rightTab === 'mrp' && (
              <div style={{ padding: 6 }} data-inv-mrp-panel="1">
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, flexWrap: 'wrap', gap: 6 }}>
                  <div className="seg-group">
                    <button type="button" className={`seg-btn ${mrpSubView === 'waves' ? 'active' : ''}`} onClick={() => setMrpSubView('waves')}>
                      分波请购清单
                    </button>
                    <button type="button" data-inv-mrp-dual-btn="1" className={`seg-btn ${mrpSubView === 'dual' ? 'active' : ''}`} onClick={() => setMrpSubView('dual')}>
                      🔀 双源分单与阶梯报价 ({dualData?.summary.dual_sourced_count ?? 0})
                    </button>
                  </div>
                </div>
                {mrpSubView === 'dual' && dualData ? (
                  <div data-inv-dual-panel="1">
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 8, marginBottom: 10 }}>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#fef2f2', border: '1px solid #fecaca', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>触发双源分单</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 16, color: '#dc2626' }}>{dualData.summary.dual_sourced_count} 项</div>
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#eff6ff', border: '1px solid #bfdbfe', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>命中阶梯折扣</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 16, color: '#1d4ed8' }}>{dualData.summary.price_break_count} 项</div>
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#ecfdf5', border: '1px solid #a7f3d0', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>阶梯采购净省</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 16, color: '#059669' }}>¥{fmtNum(dualData.summary.net_procurement_saving_yuan / 10000, 2)} 万</div>
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#fffbeb', border: '1px solid #fde68a', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>防断供分流总量</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 15, color: '#b45309' }}>{fmtNum(dualData.summary.capacity_overflow_mitigated_qty, 0)}</div>
                      </div>
                    </div>
                    <table className="v136-table" style={{ fontSize: 11.5 }}>
                      <thead>
                        <tr>
                          <th>物料 / 首波需求</th>
                          <th>主供 / 二供分单配比</th>
                          <th>阶梯档位</th>
                          <th className="num">阶梯降本</th>
                        </tr>
                      </thead>
                      <tbody>
                        {dualData.items.slice(0, 25).map((ds) => (
                          <tr key={ds.material_id}>
                            <td>
                              <div style={{ fontWeight: 600 }}>{ds.material_name}</div>
                              <div className="muted">{ds.material_id} · 需 {fmtNum(ds.first_wave_qty, 0)} / 上限 {fmtNum(ds.primary_weekly_cap, 0)} {ds.unit}</div>
                            </td>
                            <td>
                              {ds.allocations.map((al, idx) => (
                                <div key={`${al.role}-${idx}`} style={{ marginBottom: 2 }}>
                                  <span className={`pill ${al.role === '主供' ? 'pill-info' : 'pill-warn'}`} style={{ fontSize: 10, padding: '0 4px', marginRight: 4 }}>{al.role}</span>
                                  <span className="tnum">{fmtNum(al.qty, 0)} {ds.unit}</span>
                                  <span className="muted" style={{ marginLeft: 4 }}>({al.cap_util_pct}% · {al.lead_time_days}d)</span>
                                </div>
                              ))}
                            </td>
                            <td>
                              <span className={`pill ${ds.price_break_applied ? 'pill-ok' : 'pill-neutral'}`} style={{ fontSize: 10 }}>{ds.tier_label}</span>
                            </td>
                            <td className="num tnum" style={{ fontWeight: 700, color: ds.price_break_saving_yuan > 0 ? '#059669' : '#64748b' }}>
                              {ds.price_break_saving_yuan > 0 ? `−¥${fmtNum(ds.price_break_saving_yuan, 0)}` : '—'}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : mrpData && (
                  <>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 8, marginBottom: 10 }}>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#fef2f2', border: '1px solid #fecaca', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>停线急单（硬断料）</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 16, color: '#dc2626' }}>{mrpData.summary.hard_stockout_count ?? mrpData.summary.overdue_count} 项</div>
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#fffbeb', border: '1px solid #fde68a', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>今日补采（安全水位）</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 16, color: '#b45309' }}>{mrpData.summary.safety_warn_count ?? 0} 项 · 本周 {mrpData.summary.this_week_count}</div>
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#ecfdf5', border: '1px solid #a7f3d0', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>首波需现金（分波降压）</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 16, color: '#059669' }}>¥{fmtNum((mrpData.summary.first_wave_spend_yuan ?? mrpData.summary.total_est_spend_yuan) / 10000, 1)} 万</div>
                      </div>
                      <div style={{ padding: '8px 10px', borderRadius: 8, background: '#eff6ff', border: '1px solid #bfdbfe', fontSize: 12 }}>
                        <div className="muted" style={{ fontSize: 11 }}>30天累计（{mrpData.mo_count} MO+{mrpData.planned_order_count} PL）</div>
                        <div className="tnum" style={{ fontWeight: 700, fontSize: 16, color: '#1d4ed8' }}>¥{fmtNum(mrpData.summary.total_est_spend_yuan / 10000, 1)} 万</div>
                      </div>
                    </div>
                    <table className="v136-table">
                      <thead>
                        <tr>
                          <th style={{ whiteSpace: 'nowrap' }}>原料 / 供应商</th>
                          <th className="num" style={{ whiteSpace: 'nowrap' }}>4周毛需 (含损耗{mrpData.scrap_pct}%)</th>
                          <th className="num" style={{ whiteSpace: 'nowrap' }}>首波请购 / 30天累计</th>
                          <th style={{ whiteSpace: 'nowrap' }}>最晚下单日</th>
                          <th style={{ whiteSpace: 'nowrap' }}>紧迫度</th>
                          <th style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {mrpData.items.filter((x) => x.suggested_order_qty > 0).slice(0, 25).map((r) => (
                          <tr key={r.material_id}>
                            <td>
                              <div style={{ fontWeight: 600, fontSize: 12 }}>{r.material_name}</div>
                              <div className="muted" style={{ fontSize: 11 }}>{r.material_id} · {r.supplier} · LT {r.lead_time_days}d · MOQ {fmtNum(r.moq, 0)} · {r.planned_orders?.length ?? 1}波</div>
                            </td>
                            <td className="num tnum">{fmtNum(r.total_gross_req, 0)} {r.unit}</td>
                            <td className="num tnum">
                              <div style={{ color: '#059669', fontWeight: 700 }}>首波 {fmtNum(r.first_wave_qty ?? r.suggested_order_qty, 0)} {r.unit}</div>
                              <div style={{ fontSize: 11, color: '#64748b' }}>累计 {fmtNum(r.suggested_order_qty, 0)} {r.unit}</div>
                            </td>
                            <td className="tnum" style={{ fontSize: 12 }}>{r.order_release_date || '—'}</td>
                            <td>
                              <span className={`pill ${r.urgency === '停线急单' || r.urgency === '今日必下' ? 'pill-err' : r.urgency === '今日补采' || r.urgency === '本周下单' ? 'pill-warn' : 'pill-info'}`} style={{ fontSize: 10.5 }}>
                                {r.urgency}
                              </span>
                            </td>
                            <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                              <button
                                type="button"
                                className="btn btn-xs btn-primary"
                                disabled={mrpBusyId === r.material_id}
                                onClick={() => void handleReleaseMrpPo(r)}
                              >
                                {mrpBusyId === r.material_id ? '下发中…' : '下发首波PO'}
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {mrpData.released_pos.length > 0 && (
                      <div style={{ marginTop: 10, paddingTop: 8, borderTop: '1px dashed #cbd5e1' }}>
                        <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 4 }}>已下发采购单（{mrpData.released_pos.length}）</div>
                        {mrpData.released_pos.slice(0, 6).map((po) => (
                          <div key={po.po_id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11.5, padding: '3px 0' }}>
                            <span><b>{po.po_id}</b> · {po.material_name} × {fmtNum(po.order_qty, 0)} {po.unit} · ETA {po.eta_date}</span>
                            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                              <span className={`pill ${po.status === '已下达' ? 'pill-ok' : ''}`} style={{ fontSize: 10 }}>{po.status}</span>
                              {po.status === '已下达' && (
                                <button type="button" className="btn btn-xs" disabled={mrpBusyId === po.po_id} onClick={() => void handleCancelMrpPo(po.po_id)}>撤销</button>
                              )}
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}

            {rightTab === 'fefo' && (
              <div style={{ padding: 6 }} data-inv-fefo-panel="1">
                {fefoAlloc && fefoAlloc.enabled && (
                  <>
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 8, marginBottom: 10 }}>
                      {fefoAlloc.tiers.map((t) => (
                        <div
                          key={t.tier_code}
                          style={{
                            padding: '8px 10px',
                            borderRadius: 8,
                            border: '1px solid #e2e8f0',
                            background: t.color === 'ok' ? '#ecfdf5' : t.color === 'info' ? '#eff6ff' : t.color === 'warn' ? '#fffbeb' : '#fef2f2',
                            fontSize: 12,
                          }}
                        >
                          <div style={{ fontSize: 11, color: '#334155', fontWeight: 600 }}>{t.tier_name}</div>
                          <div className="tnum" style={{ fontWeight: 700, fontSize: 15, marginTop: 2 }}>{fmtNum(t.qty, 0)} {_uom}</div>
                          <div className="muted" style={{ fontSize: 10.5 }}>{t.lot_count} 批 · ¥{fmtNum(t.value_yuan / 10000, 1)} 万</div>
                        </div>
                      ))}
                    </div>
                    <div className="muted" style={{ fontSize: 11.5, marginBottom: 6 }}>
                      严格按到期日先后（FEFO）排列 · 未来 15 天即将跌出商超允收线：<b>{fefoAlloc.summary.fefo_urgent_lots}</b> 批 · 分层分货可挽回潜在报损 <b>¥{fmtNum(fefoAlloc.summary.avoided_scrap_yuan / 10000, 1)} 万</b>
                    </div>
                    <table className="v136-table">
                      <thead>
                        <tr>
                          <th style={{ whiteSpace: 'nowrap' }}>批号 / 商品</th>
                          <th style={{ whiteSpace: 'nowrap' }}>仓库</th>
                          <th className="num" style={{ whiteSpace: 'nowrap' }}>剩余效期</th>
                          <th className="num" style={{ whiteSpace: 'nowrap' }}>批量</th>
                          <th style={{ whiteSpace: 'nowrap' }}>渠道分层 / 发货建议</th>
                        </tr>
                      </thead>
                      <tbody>
                        {fefoAlloc.lots.slice(0, 30).map((lt) => (
                          <tr key={lt.lot_id}>
                            <td>
                              <div style={{ fontWeight: 600, fontSize: 12 }}>{lt.sku_name}</div>
                              <div className="muted" style={{ fontSize: 11 }}>{lt.lot_no} · 到期 {lt.expire_date}</div>
                            </td>
                            <td style={{ fontSize: 12 }}>{lt.warehouse_name}</td>
                            <td className="num tnum">
                              <span style={{ fontWeight: 600, color: lt.remaining_pct < 50 ? '#dc2626' : lt.remaining_pct < 67 ? '#b45309' : '#047857' }}>
                                {lt.remaining_pct}%
                              </span>
                              <div className="muted" style={{ fontSize: 10.5 }}>{lt.remaining_days} 天</div>
                            </td>
                            <td className="num tnum">{fmtNum(lt.qty, 0)} {_uom}</td>
                            <td>
                              <span className={`pill ${lt.tier_code === 'KA' ? 'pill-ok' : lt.tier_code === 'ECOM' ? 'pill-info' : lt.tier_code === 'CLEARANCE' ? 'pill-warn' : 'pill-err'}`} style={{ fontSize: 10.5 }}>
                                {lt.tier_code === 'KA' ? 'KA商超' : lt.tier_code === 'ECOM' ? '电商优先' : lt.tier_code === 'CLEARANCE' ? '折扣清仓' : '红线拦截'}
                              </span>
                              <div className="muted" style={{ fontSize: 10.5, marginTop: 2 }}>{lt.dispatch_advice}</div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
              </div>
            )}

            {rightTab === 'stock' && (
              <>
                <table className="v136-table">
                  <thead>
                    <tr>
                      <th>商品 / 仓库</th>
                      <th className="num">现有库存</th>
                      <th className="num">安全库存</th>
                      <th className="num"><TermTip term="DOS" label="可售天数" /></th>
                      <th>健康状态</th>
                      <th style={{ textAlign: 'right' }}>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pagedInvRows.map((r, idx) => (
                      <tr key={`${r.sku_id}-${r.warehouse || idx}`}>
                        <td>
                          <div style={{ fontWeight: 500 }}>{r.sku_name}</div>
                          <div style={{ fontSize: 11, color: '#64748b' }}>{r.sku_id} · {r.warehouse || '全网'}</div>
                        </td>
                        <td className="num tnum">{fmtNum(r.on_hand)}</td>
                        <td className="num tnum">{fmtNum(r.safety_stock)}</td>
                        <td className="num tnum">{fmtNum(r.dos_days, 1)} 天</td>
                        <td><span className={`v136-status ${String(r.status || '').includes('缺') || String(r.status || '').includes('低') ? 'is-risk' : String(r.status || '').includes('临期') || String(r.status || '').includes('积压') ? 'is-warn' : 'is-ok'}`}>{r.status || '健康'}</span></td>
                        <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                          <button
                            type="button"
                            className="btn btn-xs btn-soft"
                            onClick={() => navigate(`/sop?tab=product&sku=${encodeURIComponent(r.sku_id)}`)}
                          >
                            去调拨/补产 →
                          </button>
                        </td>
                      </tr>
                    ))}
                    {filteredInvRows.length === 0 && (
                      <tr><td colSpan={6} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>暂无匹配成品库存水位数据</td></tr>
                    )}
                  </tbody>
                </table>
                {filteredInvRows.length > STOCK_PAGE_SIZE && (
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 10px', borderTop: '1px solid #e2e8f0', fontSize: 12, color: '#475569' }}>
                    <span className="tnum">第 {stockPage} / {totalStockPages} 页 · 全量共 {filteredInvRows.length} 款 SKU</span>
                    <div style={{ display: 'flex', gap: 6 }}>
                      <button type="button" className="btn btn-xs" disabled={stockPage <= 1} onClick={() => setStockPage((p) => Math.max(1, p - 1))}>
                        上一页
                      </button>
                      <button type="button" className="btn btn-xs" disabled={stockPage >= totalStockPages} onClick={() => setStockPage((p) => Math.min(totalStockPages, p + 1))}>
                        下一页
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      </section>

      <ModalShell
        open={fefoOpen}
        onClose={() => setFefoOpen(false)}
        width={560}
        title="原料 FEFO 先到期先领批次预览"
        subtitle={fefoData?.material_id
          ? `物料：${fefoData.material_id} · 本次分配 ${fefoData.allocated_total != null ? fmtNum(fefoData.allocated_total) : '—'} / 需求 ${fefoData.required_qty != null ? fmtNum(fefoData.required_qty) : '—'}`
          : '按到期日升序优先消耗近效期非隔离批次'}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
          <span style={{ fontSize: 12, color: '#475569' }}>切换原料：</span>
          <select
            className="v3-select"
            value={fefoMatId}
            onChange={(e) => void openFefoPreview(e.target.value)}
            style={{ maxWidth: 320 }}
          >
            {matRows.map((m) => (
              <option key={m.material_id} value={m.material_id}>
                {m.material_id} · {m.material_name}（{m.truth_status || m.status}）
              </option>
            ))}
            {matRows.length === 0 && <option value="M-021">M-021 · 礼盒内托</option>}
          </select>
        </div>
        {fefoLoading && <div className="empty-state">加载先到期先出批次中…</div>}
        {!fefoLoading && (
          <table className="data-table" style={{ fontSize: 12 }}>
            <thead>
              <tr>
                <th>批次号</th>
                <th>到期日</th>
                <th style={{ textAlign: 'right' }}>剩余效期</th>
                <th style={{ textAlign: 'right' }}>分配数量</th>
              </tr>
            </thead>
            <tbody>
              {(fefoData?.allocations || []).map((lot, idx) => (
                <tr key={`${lot.lot_id || idx}`}>
                  <td><strong>{lot.batch_no || lot.lot_id}</strong></td>
                  <td className="tnum">{lot.expire_date || lot.expiry_date || '—'}</td>
                  <td className="tnum" style={{ textAlign: 'right' }}>
                    {lot.remaining_days != null ? `${lot.remaining_days} 天` : '—'}
                  </td>
                  <td className="tnum" style={{ textAlign: 'right' }}>{fmtNum(lot.allocated_qty ?? lot.qty ?? 0)}</td>
                </tr>
              ))}
              {(fefoData?.allocations || []).length === 0 && (
                <tr><td colSpan={4} style={{ textAlign: 'center', color: '#64748b', padding: 16 }}>暂无可分配非隔离批次</td></tr>
              )}
            </tbody>
          </table>
        )}
      </ModalShell>

      <PlanBranchDiffModal
        open={Boolean(nearExpiryBranch)}
        branch={nearExpiryBranch}
        onClose={() => setNearExpiryBranch(null)}
        onBranchChange={(next) => setNearExpiryBranch(next)}
        onMerged={() => {
          setNearExpiryBranch(null);
          pushToast('ok', '临期处置分支已合并生效');
          refreshAll();
          void loadAll();
        }}
      />
    </div>
  );
}
