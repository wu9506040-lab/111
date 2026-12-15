import { useEffect, useMemo, useRef, useState, type ReactElement } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Area, CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { apiGet, apiPost, apiPut, exportDownloadUrl, fmtNum } from '../api/client';
import { ChartTooltipCard, TooltipRow, fmtSignedQty, formatQtyAxis, niceAxisUpper } from '../components/ChartUtils';
import { SlideDrawer } from '../components/SlideDrawer';
import { useAppContext } from '../store/AppContext';
import { formatMonthAxis, formatWeekAxis, formatWeekRange, formatWeekTooltipTitle } from '../utils/weekFormat';

interface DemandSkuRow {
  sku_id: string;
  sku_name: string;
  category: string;
  main_line: string;
  unit: string;
  status: string;
  demand_class: string;
  selected_model: string;
  hist_12w: number;
  baseline_12w: number;
  factor_12w: number;
  event_12w: number;
  current_12w: number;
  wape_baseline: number | null;
  wape_with_events: number | null;
  fva: number | null;
  pending_events: number;
  adopted_events: number;
  risk_level: string;
  risk_reason: string;
}

interface DemandOverview {
  version: string;
  kpis: {
    baseline_wape: number;
    adjusted_wape: number | null;
    fva: number | null;
    fva_negative_skus: number;
    forecast_12w_total: number;
    event_impact_total: number;
    adopted_events: number;
    pending_events: number;
    intercepted_events: number;
  };
  skus: DemandSkuRow[];
}

interface ScopeNode {
  id: string;
  label: string;
  sub_label?: string;
  level: string;
  wape: number | null;
  demand_class: string;
  qty: number;
  unit_price: number;
  pending_events: number;
  children: ScopeNode[];
}

interface ScopeData {
  version: string;
  tree: ScopeNode;
  nodes: Record<string, ScopeNode>;
  classes: Record<string, number>;
  flat_forecast: {
    week_start: string;
    sku_id: string;
    category: string;
    baseline_qty: number;
    current_qty: number;
    ci_lower: number;
    ci_upper: number;
  }[];
  flat_history: { week_start: string; sku_id: string; category: string; actual_qty: number; restored_qty: number; stockout_days: number }[];
  summary: {
    scope_label: string;
    forecast_8w_total: number;
    avg_price: number;
    wape_4w: number;
    bias_4w: number;
    bias_state: string;
    fva: number | null;
    pending_events: number;
    sku_count: number;
    anchor_week?: string;
    horizon_weeks?: number;
  };
}

interface Activity {
  event_id: string;
  event_type: string;
  sku_id: string;
  sku_name: string;
  start_week: string;
  end_week: string;
  total_impact: number;
  status: string;
  owner: string;
  reason: string;
  source: string;
  week_delta: number;
  delta_qty: number;
  included: boolean;
  ignored: boolean;
}

interface Block {
  week_start: string;
  week_label: string;
  base_qty: number;
  seasonal_qty: number;
  activity_qty: number;
  pullforward_qty: number;
  consensus_qty: number;
  formula: string;
  formula_closed: boolean;
  activities: Activity[];
}

interface MatrixRow {
  week_start: string;
  week_label: string;
  yoy_qty: number | null;
  baseline_qty: number;
  activity_qty: number;
  sales_target_qty: number;
  consensus_qty: number;
  aps_scheduled_qty?: number;
  supply_demand_gap?: number;
  diff_qty: number;
  edited: boolean;
  closed: boolean;
}

interface Board {
  version: string;
  previous_version: string;
  weeks: string[];
  matrix: MatrixRow[];
  blocks: Block[];
  activities: Activity[];
  formula_closed: boolean;
  locked: boolean;
  aps_feedback_by_sku?: Record<string, Record<string, number>>;
  aps_feedback_by_cat?: Record<string, Record<string, number>>;
}

interface NetReqItem {
  sku_id: string;
  sku_name: string;
  category: string;
  main_line: string;
  source_week: string;
  gross_qty: number;
  available_inv: number;
  safety_stock_qty: number;
  net_qty: number;
  customer_due_date: string;
  latest_finish_date: string;
}

interface NetReqSummary {
  version: string;
  safety_stock_days: number;
  transit_lead_days: number;
  total_net_qty: number;
  pending_order_count: number;
  items: NetReqItem[];
  pending_pool: NetReqItem[];
}

interface SkuDetail {
  sku: { sku_id: string; sku_name: string; category: string; main_line: string; unit: string; status: string; demand_class?: string };
  history: { week_start: string; actual_qty: number | null; restored_qty: number | null; stockout_days: number }[];
  forecast: {
    week_start: string;
    baseline_qty: number;
    factor_qty: number;
    event_qty: number;
    current_qty: number;
    ci_lower: number;
    ci_upper: number;
  }[];
  model_selection: {
    selected_model: string;
    wape_baseline: number | null;
    wape_with_events: number | null;
    fva: number | null;
    selection_reason?: string;
  } | null;
}

interface ChartPoint {
  key: string;
  label: string;
  phase: 'history' | 'forecast';
  actual: number | null;
  restored: number | null;
  baseline: number | null;
  consensus: number | null;
  band: [number, number] | null;
  eventDelta: number;
  activityCount: number;
}

type Metric = 'qty' | 'amount';
type Granularity = 'week' | 'month';
type TreeFilter = 'all' | 'exception' | 'highbias';
type RollingWindow = 8 | 12 | 16;

function windowSplit(w: RollingWindow): { histN: number; futureN: number } {
  if (w === 8) return { histN: 2, futureN: 6 };
  if (w === 16) return { histN: 4, futureN: 12 };
  return { histN: 4, futureN: 8 };
}

function addDaysIso(iso: string, days: number): string {
  const parts = iso.slice(0, 10).split('-').map(Number);
  const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + days));
  return dt.toISOString().slice(0, 10);
}

function activityId(a: Activity): string {
  return `${a.event_id}-${a.start_week}`;
}

function skuOfNode(id: string): string {
  const parts = id.split(':');
  return parts[0] === 'wh' ? parts[1] || '' : parts[0] === 'spu' ? parts[1] || '' : '';
}

function weekLabel(iso: string): string {
  return iso ? iso.slice(5).replace('-', '/') : '—';
}

function monthKey(iso: string): string {
  return iso.slice(0, 7);
}

export default function DemandPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const {
    meta, version, setVersion, factory, selectedSku, setSelectedSku, refreshTick, refreshAll,
    pushToast, currentUser, simState, openGlobalSim,
  } = useAppContext();

  const [overview, setOverview] = useState<DemandOverview | null>(null);
  const [scope, setScope] = useState<ScopeData | null>(null);
  const [board, setBoard] = useState<Board | null>(null);
  const [detail, setDetail] = useState<SkuDetail | null>(null);
  const [metric, setMetric] = useState<Metric>('qty');
  const [granularity, setGranularity] = useState<Granularity>('week');
  const [rollingWindow, setRollingWindow] = useState<RollingWindow>(12);
  const { histN, futureN } = windowSplit(rollingWindow);
  const [selectedNodeId, setSelectedNodeId] = useState('root');
  const [expanded, setExpanded] = useState<Set<string>>(new Set(['root']));
  const [treeSearch, setTreeSearch] = useState('');
  const [treeFilter, setTreeFilter] = useState<TreeFilter>('all');
  const [selectedWeek, setSelectedWeek] = useState('');
  const [draftCell, setDraftCell] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState('');
  const [pipelineBusy, setPipelineBusy] = useState(false);
  const [eventsOpen, setEventsOpen] = useState(false);
  const [ledgerOpen, setLedgerOpen] = useState(false);
  const [eventRows, setEventRows] = useState<Activity[]>([]);
  const [eventLoading, setEventLoading] = useState(false);
  const [manualStamp, setManualStamp] = useState('');
  const [ssDays, setSsDays] = useState<number>(7);
  const [transitDays, setTransitDays] = useState<number>(2);
  const [netReq, setNetReq] = useState<NetReqSummary | null>(null);
  const urlIntentHandled = useRef(false);

  const activeVersion = meta?.enterprise.active_version || '';
  const effectiveVersion = version || overview?.version || activeVersion;
  const archived = Boolean(activeVersion && effectiveVersion && effectiveVersion !== activeVersion);

  useEffect(() => {
    let alive = true;
    apiGet<DemandOverview>('/demand/overview', { version: version || undefined, factory, mode: 'adj' })
      .then((res) => { if (alive) setOverview(res); })
      .catch((e) => { if (alive) pushToast('err', `需求总览加载失败：${(e as Error).message}`); });
    return () => { alive = false; };
  }, [version, factory, refreshTick, pushToast]);

  useEffect(() => {
    let alive = true;
    apiGet<ScopeData>('/demand/scope', { version: version || undefined, factory, horizon_weeks: futureN })
      .then((res) => { if (alive) setScope(res); })
      .catch((e) => { if (alive) pushToast('err', `Middle-Out 树加载失败：${(e as Error).message}`); });
    return () => { alive = false; };
  }, [version, factory, futureN, refreshTick, pushToast]);

  useEffect(() => {
    let alive = true;
    apiGet<Board>('/demand/consensus', { version: version || undefined, factory, horizon_weeks: futureN })
      .then((res) => {
        if (!alive) return;
        setBoard(res);
        setSelectedWeek((prev) => (prev && res.weeks.includes(prev) ? prev : res.weeks[0] || ''));
      })
      .catch((e) => { if (alive) pushToast('err', `S&OP 共识矩阵加载失败：${(e as Error).message}`); });
    return () => { alive = false; };
  }, [version, factory, futureN, refreshTick, pushToast]);

  useEffect(() => {
    if (!selectedSku) return;
    let alive = true;
    apiGet<SkuDetail>(`/demand/skus/${selectedSku}`, { version: version || undefined, horizon_weeks: 12 })
      .then((res) => { if (alive) setDetail(res); })
      .catch(() => { if (alive) setDetail(null); });
    return () => { alive = false; };
  }, [selectedSku, version, refreshTick]);

  useEffect(() => {
    if (!overview || urlIntentHandled.current) return;
    if (searchParams.get('openEvents') === '1') {
      urlIntentHandled.current = true;
      void openEvents();
    }
  }, [overview, searchParams]);

  useEffect(() => {
    let alive = true;
    apiGet<NetReqSummary>('/demand/net-requirements', {
      version: version || undefined,
      factory,
      safety_stock_days: ssDays,
      transit_lead_days: transitDays,
    })
      .then((res) => { if (alive) setNetReq(res); })
      .catch(() => {});
    return () => { alive = false; };
  }, [version, factory, ssDays, transitDays, refreshTick]);

  useEffect(() => { setManualStamp(''); }, [effectiveVersion]);

  const selectedNode = scope?.nodes[selectedNodeId] || scope?.tree || null;
  const selectedSkuId = skuOfNode(selectedNodeId) || selectedSku;
  const selectedRow = overview?.skus.find((s) => s.sku_id === selectedSkuId) || null;
  const isSkuScope = selectedNode?.level === 'spu' || selectedNode?.level === 'warehouse';
  const scopedRow = isSkuScope ? selectedRow : null;
  const scopedLabel = selectedNode?.level === 'root' ? '集团大盘' : (selectedNode?.label || '集团大盘');
  const scopedUnit = scopedRow?.unit || '件';
  const selectedBlock = board?.blocks.find((b) => b.week_start === selectedWeek) || board?.blocks[0] || null;

  const nodeRatio = useMemo(() => {
    if (!selectedNode || !scope) return 1;
    if (selectedNode.level === 'warehouse') {
      const parent = scope.nodes[`spu:${skuOfNode(selectedNode.id)}`];
      return parent && parent.qty > 0 ? selectedNode.qty / parent.qty : 1;
    }
    return 1;
  }, [selectedNode, scope]);

  const nodeFilter = (row: { sku_id: string; category: string }): boolean => {
    if (!selectedNode || selectedNode.level === 'root') return true;
    if (selectedNode.level === 'category') return row.category === selectedNode.label;
    if (selectedNode.level === 'spu' || selectedNode.level === 'warehouse') return row.sku_id === skuOfNode(selectedNode.id);
    return true;
  };

  const ledgerRows = overview ? overview.skus.filter((s) => nodeFilter(s)) : [];
  const ledgerBase = ledgerRows.reduce((acc, s) => acc + s.baseline_12w, 0);
  const ledgerFactor = ledgerRows.reduce((acc, s) => acc + s.factor_12w, 0);
  const ledgerEvent = ledgerRows.reduce((acc, s) => acc + s.event_12w, 0);
  const ledgerTotal = ledgerRows.reduce((acc, s) => acc + s.current_12w, 0);
  const ledgerTop = [...ledgerRows].sort((a, b) => b.current_12w - a.current_12w).slice(0, 3);
  const ledgerAnomalies = [...ledgerRows]
    .filter((s) => s.status !== '停产' && (s.risk_level === '高' || s.pending_events > 0 || (s.wape_with_events ?? s.wape_baseline ?? 0) > 15))
    .sort((a, b) => (b.pending_events * 100 + (b.wape_with_events ?? b.wape_baseline ?? 0)) - (a.pending_events * 100 + (a.wape_with_events ?? a.wape_baseline ?? 0)))
    .slice(0, 3);

  const displayUnit = metric === 'amount' ? '万元' : scopedUnit;
  const anchorWeek = scope?.summary.anchor_week || board?.weeks[0] || '2026-12-07';
  const anchorYear = Number(anchorWeek.slice(0, 4)) || 2026;

  const chartData = useMemo<ChartPoint[]>(() => {
    if (!scope) return [];
    const amountFactor = metric === 'amount' ? ((selectedNode?.unit_price || scope.summary.avg_price || 0) / 10000) : 1;
    // 严格按 7 天连续生成 histN 历史周 + futureN 未来周（以 anchorWeek=2026-12-07 为起点，零跳周）
    const weeksHist = Array.from({ length: histN }, (_, idx) => addDaysIso(anchorWeek, -7 * (histN - idx)));
    const weeksFc = Array.from({ length: futureN }, (_, idx) => addDaysIso(anchorWeek, 7 * idx));

    const histRows = scope.flat_history.filter(nodeFilter);
    const histAgg = new Map<string, { actual: number; restored: number }>();
    histRows.forEach((r) => {
      if (!weeksHist.includes(r.week_start)) return;
      const cur = histAgg.get(r.week_start) || { actual: 0, restored: 0 };
      cur.actual += r.actual_qty;
      cur.restored += r.restored_qty;
      histAgg.set(r.week_start, cur);
    });
    const fcRows = scope.flat_forecast.filter(nodeFilter);
    const fcAgg = new Map<string, { baseline: number; current: number; p10: number; p90: number }>();
    fcRows.forEach((r) => {
      if (!weeksFc.includes(r.week_start)) return;
      const cur = fcAgg.get(r.week_start) || { baseline: 0, current: 0, p10: 0, p90: 0 };
      cur.baseline += r.baseline_qty;
      cur.current += r.current_qty;
      cur.p10 += r.ci_lower;
      cur.p90 += r.ci_upper;
      fcAgg.set(r.week_start, cur);
    });
    const points: ChartPoint[] = [];
    weeksHist.forEach((ws) => {
      const a = histAgg.get(ws) || { actual: 0, restored: 0 };
      points.push({
        key: ws,
        label: formatWeekAxis(ws, anchorYear),
        phase: 'history',
        actual: Number((a.actual * nodeRatio * amountFactor).toFixed(1)),
        restored: Number((a.restored * nodeRatio * amountFactor).toFixed(1)),
        baseline: null,
        consensus: null,
        band: null,
        eventDelta: 0,
        activityCount: 0,
      });
    });
    weeksFc.forEach((ws) => {
      const a = fcAgg.get(ws) || { baseline: 0, current: 0, p10: 0, p90: 0 };
      const block = board?.blocks.find((b) => b.week_start === ws);
      const activityTotal = block ? block.activities.reduce((acc, x) => acc + (x.included ? x.delta_qty : 0), 0) : 0;
      points.push({
        key: ws,
        label: formatWeekAxis(ws, anchorYear),
        phase: 'forecast',
        actual: null,
        restored: null,
        baseline: Number((a.baseline * nodeRatio * amountFactor).toFixed(1)),
        consensus: Number((a.current * nodeRatio * amountFactor).toFixed(1)),
        band: [
          Number((a.p10 * nodeRatio * amountFactor).toFixed(1)),
          Number((a.p90 * nodeRatio * amountFactor).toFixed(1)),
        ],
        eventDelta: Number((activityTotal * nodeRatio * amountFactor).toFixed(1)),
        activityCount: block ? block.activities.filter((x) => x.included).length : 0,
      });
    });
    // 在最后一周历史实绩点（W49 11/30）补写纯绘图衔接点，消除 W49 → W50 曲线断点（Tooltip 仍仅展示历史实绩）
    const lastHistPoint = [...points].reverse().find((p) => p.phase === 'history');
    if (lastHistPoint && lastHistPoint.actual != null) {
      lastHistPoint.baseline = lastHistPoint.actual;
      lastHistPoint.consensus = lastHistPoint.actual;
    }
    if (granularity === 'week') return points;
    const groups = new Map<string, ChartPoint[]>();
    points.forEach((p) => groups.set(monthKey(p.key), [...(groups.get(monthKey(p.key)) || []), p]));
    const monthly = Array.from(groups.entries()).map<ChartPoint>(([mk, rows]) => {
      const sum = (pick: (p: ChartPoint) => number | null) => rows.reduce((acc, p) => acc + Number(pick(p) || 0), 0);
      const history = rows.every((p) => p.phase === 'history');
      return {
        ...rows[0],
        key: `${mk}-01`,
        label: formatMonthAxis(mk),
        phase: history ? 'history' : 'forecast',
        actual: history ? Number(sum((p) => p.actual).toFixed(1)) : null,
        restored: history ? Number(sum((p) => p.restored).toFixed(1)) : null,
        baseline: history ? null : Number(sum((p) => p.baseline).toFixed(1)),
        consensus: history ? null : Number(sum((p) => p.consensus).toFixed(1)),
        band: history ? null : [Number(sum((p) => p.band?.[0] ?? 0).toFixed(1)), Number(sum((p) => p.band?.[1] ?? 0).toFixed(1))],
        eventDelta: sum((p) => p.eventDelta),
        activityCount: rows.reduce((acc, p) => acc + p.activityCount, 0),
      };
    });
    const lastHistMonth = [...monthly].reverse().find((p) => p.phase === 'history');
    if (lastHistMonth && lastHistMonth.actual != null) {
      lastHistMonth.baseline = lastHistMonth.actual;
      lastHistMonth.consensus = lastHistMonth.actual;
    }
    return monthly;
  }, [scope, board, selectedNodeId, selectedNode, granularity, metric, nodeRatio, histN, futureN, anchorWeek, anchorYear]);

  const historyPoints = chartData.filter((p) => p.phase === 'history');
  const forecastPoints = chartData.filter((p) => p.phase === 'forecast');
  const firstHistory = historyPoints[0];
  const lastHistory = historyPoints[historyPoints.length - 1];
  const firstForecast = forecastPoints[0];
  const lastForecast = forecastPoints[forecastPoints.length - 1];

  const visibleSkuIds = useMemo(() => {
    if (!overview) return new Set<string>();
    const kw = treeSearch.trim().toLowerCase();
    return new Set(
      overview.skus
        .filter((s) => {
          const wape = s.wape_with_events ?? s.wape_baseline ?? 0;
          if (treeFilter === 'exception' && s.pending_events === 0 && wape <= 15) return false;
          if (treeFilter === 'highbias' && wape <= 15) return false;
          return !kw || `${s.sku_name}${s.sku_id}${s.category}`.toLowerCase().includes(kw);
        })
        .map((s) => s.sku_id),
    );
  }, [overview, treeFilter, treeSearch]);

  if (!overview || !scope || !board) return <div className="empty-state"><div>正在加载销售预测工作台…</div></div>;

  const summary = scope.summary;
  const total8 = forecastPoints.reduce((acc, p) => acc + Number(p.consensus || 0), 0);
  const scopeWape = selectedNode?.wape ?? summary.wape_4w;
  const scopeSkuCount = selectedNode?.level === 'category'
    ? selectedNode.children.length
    : selectedNode?.level === 'root' || !selectedNode
      ? summary.sku_count
      : 1;
  const scopePending = selectedNode?.pending_events ?? summary.pending_events;
  const publishedStamp = (meta?.versions ?? []).find((v) => v.version === effectiveVersion)?.published_at || '';
  const stamp = manualStamp || publishedStamp;
  const riskCount = overview.skus.filter((s) => s.pending_events > 0 || (s.wape_with_events ?? s.wape_baseline ?? 0) > 15).length;

  async function refreshBoard() {
    const res = await apiGet<Board>('/demand/consensus', { version: version || undefined, factory, horizon_weeks: futureN });
    setBoard(res);
    setSelectedWeek((prev) => (prev && res.weeks.includes(prev) ? prev : res.weeks[0] || ''));
  }

  async function handleDecision(activity: Activity, decision: 'adopt' | 'reject') {
    setBusy(activity.event_id);
    try {
      await apiPost<{ new_status: string; total_impact: number }>(`/demand/events/${activity.event_id}/decision`, {
        decision,
        actor: currentUser?.display_name || '需求计划员',
        notes: decision === 'adopt' ? '共识会上纳入预测' : '共识会上忽略，不计入预测',
      });
      await refreshBoard();
      refreshAll();
      pushToast('ok', `${activity.event_id} 已${decision === 'adopt' ? '纳入' : '忽略'}，共识预测已实时重算`);
    } catch (e) {
      pushToast('err', `活动决策失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function commitCell(row: MatrixRow) {
    if (!board) return;
    const raw = draftCell[row.week_start];
    if (raw == null) return;
    const value = Number(raw);
    if (!Number.isFinite(value) || value < 0) {
      pushToast('warn', '共识预测必须是非负数字');
      return;
    }
    if (Math.abs(value - row.consensus_qty) < 0.05) {
      setDraftCell((prev) => { const next = { ...prev }; delete next[row.week_start]; return next; });
      return;
    }
    setBusy(`cell-${row.week_start}`);
    try {
      const res = await apiPut<Board>('/demand/consensus', {
        version: board.version,
        week_start: row.week_start,
        consensus_qty: value,
        actor: currentUser?.display_name || '需求计划员',
      });
      setBoard(res);
      setDraftCell((prev) => { const next = { ...prev }; delete next[row.week_start]; return next; });
      pushToast('ok', `${formatWeekRange(row.week_start, anchorYear)} 共识预测已保存，需求构成公式同步闭合`);
    } catch (e) {
      pushToast('err', `共识预测保存失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function handleSplit() {
    if (!board || !selectedBlock) return;
    setBusy('split');
    try {
      const res = await apiPost<{ total: number; children: { child_key: string; qty: number }[] }>('/demand/consensus/split', {
        version: board.version,
        week_start: selectedBlock.week_start,
        actor: currentUser?.display_name || '需求计划员',
      });
      pushToast('ok', `已按 Middle-Out 权重下拆 ${res.children.length} 个分仓 SKU，合计 ${fmtNum(res.total, 0)} 件并落库`);
    } catch (e) {
      pushToast('err', `下拆失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function handlePublish() {
    if (!board) return;
    setBusy('publish');
    try {
      const res = await apiPost<{ message: string; pending_order_count: number; total_net_qty: number; aps_otd_pct: number }>(
        '/demand/generate-work-orders',
        {
          version: board.version,
          factory,
          safety_stock_days: ssDays,
          transit_lead_days: transitDays,
          actor: currentUser?.display_name || '需求计划员',
        },
      );
      await apiPost<{ receipt_no: string; total_qty: number; message: string }>('/demand/consensus/publish', {
        version: board.version,
        weeks: board.weeks,
        actor: currentUser?.display_name || '需求计划员',
      });
      await refreshBoard();
      refreshAll();
      pushToast('ok', res.message);
    } catch (e) {
      pushToast('err', `发布排产失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function handleRunPipeline() {
    if (pipelineBusy) return;
    setPipelineBusy(true);
    try {
      const res = await apiPost<{ version: string; version_name: string; computed_at: string; elapsed_ms: number; sku_count: number }>(
        '/demand/pipeline/run', { trigger_by: '需求工作台智能重算（草稿态）', actor: currentUser.display_name },
      );
      setManualStamp(res.computed_at.replace('T', ' ').slice(0, 19));
      setVersion(res.version);
      refreshAll();
      pushToast('ok', `草稿态重算完成：${res.version_name} · ${res.sku_count} 个 SKU · ${(res.elapsed_ms / 1000).toFixed(1)} 秒`);
    } catch (e) {
      pushToast('err', `智能重算失败：${(e as Error).message}`);
    } finally {
      setPipelineBusy(false);
    }
  }

  async function openEvents() {
    setEventsOpen(true);
    setEventLoading(true);
    try {
      const rows = await apiGet<Activity[]>('/demand/events', { status: '待审核' });
      setEventRows(rows);
    } catch {
      setEventRows([]);
    } finally {
      setEventLoading(false);
    }
  }

  function toggleExpand(id: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function selectNode(node: ScopeNode) {
    setSelectedNodeId(node.id);
    const sid = skuOfNode(node.id);
    if (sid) setSelectedSku(sid);
  }

  function openLedgerSku(skuId: string) {
    if (!scope) return;
    const node = Object.values(scope.nodes).find((n) => n.level === 'spu' && skuOfNode(n.id) === skuId);
    if (node) selectNode(node);
    setLedgerOpen(true);
  }

  function renderNode(node: ScopeNode, depth: number): ReactElement | null {
    const kw = treeSearch.trim().toLowerCase();
    const children = node.children || [];
    const childMatch = children.some((c) => `${c.label}${c.sub_label || ''}`.toLowerCase().includes(kw) || (c.children || []).some((cc) => `${cc.label}${cc.sub_label || ''}`.toLowerCase().includes(kw)));
    if (kw && !`${node.label}${node.sub_label || ''}`.toLowerCase().includes(kw) && !childMatch) return null;
    const sid = skuOfNode(node.id);
    if (sid && !visibleSkuIds.has(sid)) return null;
    const isOpen = expanded.has(node.id) || Boolean(kw);
    const isSelected = node.id === selectedNodeId;
    return (
      <div key={node.id} className="v3-tree-branch">
        <div
          className={`v3-tree-node is-${node.level} ${isSelected ? 'is-selected' : ''}`}
          style={{ paddingLeft: `${6 + depth * 13}px` }}
          role="treeitem"
          tabIndex={0}
          aria-selected={isSelected}
          onClick={() => selectNode(node)}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectNode(node); } }}
        >
          <button
            type="button"
            className={`v3-tree-toggle ${isOpen ? 'is-open' : ''}`}
            aria-label={isOpen ? '收起' : '展开'}
            onClick={(e) => { e.stopPropagation(); if (children.length) toggleExpand(node.id); }}
          >
            {children.length ? (isOpen ? '▾' : '▸') : '·'}
          </button>
          <span className="v3-tree-label">
            <strong>{node.label}</strong>
            {node.sub_label && <small>{node.sub_label}</small>}
          </span>
          <span className="v3-tree-meta">
            {node.demand_class && <em>{node.demand_class}</em>}
            {node.wape != null && <em>WAPE {node.wape}%</em>}
            {node.pending_events > 0 && <i className="v3-red-dot" title={`${node.pending_events} 条待确认活动`} />}
          </span>
        </div>
        {isOpen && children.map((child) => renderNode(child, depth + 1))}
      </div>
    );
  }

  const chartTooltip = ({ active, payload }: { active?: boolean; payload?: { payload?: ChartPoint }[] }) => {
    if (!active || !payload?.length) return null;
    const pt = payload[0]?.payload;
    if (!pt) return null;
    const rows: TooltipRow[] = pt.phase === 'history'
      ? [
          { label: '实际销量', value: `${fmtNum(pt.actual, 0)} ${displayUnit}`, color: '#1e293b', bold: true },
          { label: '缺货还原需求', value: `${fmtNum(pt.restored, 0)} ${displayUnit}`, color: '#94a3b8' },
        ]
      : [
          { label: '共识预测', value: `${fmtNum(pt.consensus, 0)} ${displayUnit}`, color: '#6d28d9', bold: true },
          { label: '系统统计基线', value: `${fmtNum(pt.baseline, 0)} ${displayUnit}`, color: '#2563eb' },
          { label: 'P10–P90', value: pt.band ? `${fmtNum(pt.band[0], 0)} ~ ${fmtNum(pt.band[1], 0)}` : '—', color: '#818cf8' },
          { label: '已纳入活动净增量', value: fmtSignedQty(pt.eventDelta, displayUnit), color: '#d97706' },
        ];
    return (
      <ChartTooltipCard
        theme="light"
        minWidth={232}
        title={formatWeekTooltipTitle(pt.key, pt.phase, anchorWeek, granularity, '未来共识')}
        badge={pt.activityCount > 0 ? `${pt.activityCount} 个活动` : undefined}
        badgeTone={pt.activityCount > 0 ? 'risk' : 'forecast'}
        rows={rows}
      />
    );
  };

  const formulaBlock = selectedBlock;
  const selectedActivities = formulaBlock?.activities || [];

  return (
    <div className="v3-demand">
      <section className="v3-demand-versionbar">
        <div className="v3-version-left">
          <span className="pill pill-brand">当前生效版本</span>
          <strong className="tnum">{effectiveVersion || '—'}</strong>
          {board.locked && <span className="v3-lock-pill">🔒 基准只读</span>}
          <select
            className="ctx-select v3-select v3-window-select"
            aria-label="滚动时间区间"
            value={rollingWindow}
            onChange={(e) => setRollingWindow(Number(e.target.value) as RollingWindow)}
          >
            <option value={8}>8 周滚动（近 2 + 未来 6）</option>
            <option value={12}>12 周滚动（近 4 + 未来 8）</option>
            <option value={16}>16 周滚动（近 4 + 未来 12）</option>
          </select>
          <div className="seg-group">
            <button className={`seg-btn ${granularity === 'week' ? 'active' : ''}`} onClick={() => setGranularity('week')}>周</button>
            <button className={`seg-btn ${granularity === 'month' ? 'active' : ''}`} onClick={() => setGranularity('month')}>月</button>
          </div>
          <div className="seg-group">
            <button className={`seg-btn ${metric === 'amount' ? 'active' : ''}`} onClick={() => setMetric('amount')}>金额 万元</button>
            <button className={`seg-btn ${metric === 'qty' ? 'active' : ''}`} onClick={() => setMetric('qty')}>数量 箱/件</button>
          </div>
        </div>
        <div className="v3-demand-actions">
          <span className="v3-updated tnum">上次发布 {stamp ? stamp.replace('T', ' ').slice(5, 16) : '—'}</span>
          <button className="btn btn-sm" disabled={pipelineBusy} onClick={() => void handleRunPipeline()}>
            {pipelineBusy ? '重算中…' : '智能重算（草稿态）'}
          </button>
          <button className="btn btn-sm btn-primary" disabled={busy === 'publish'} onClick={() => void handlePublish()}>
            {busy === 'publish' ? '生成排产中…' : '发布新版至排产（生成待排工单池）'}
          </button>
          <a className="btn btn-sm" href={exportDownloadUrl('forecast', factory, effectiveVersion)}>导出</a>
        </div>
      </section>

      {archived && (
        <div className="banner banner-warn">
          正在查看历史归档版本 {effectiveVersion}，基线只读；切换回当前执行版可继续协同编辑。
          <button className="btn btn-sm" onClick={() => setVersion(activeVersion)}>返回当前执行版</button>
        </div>
      )}

      <section className="v3-scope-strip">
        <div className="v3-scope-item is-wide">
          <span>当前审阅范围</span>
          <strong>{selectedNode?.label || '集团大盘'}</strong>
          <small>{selectedNode?.demand_class || 'ABC-XYZ 全量'} · {scopeSkuCount} 个 SKU</small>
        </div>
        <div className="v3-scope-item"><span>未来 {futureN} 周预测总额</span><strong>{fmtNum(total8, metric === 'amount' ? 1 : 0)} {metric === 'amount' ? '万元' : '件'}</strong></div>
        <div className="v3-scope-item"><span>近 4 周 WAPE</span><strong>{scopeWape}%</strong></div>
        <div className="v3-scope-item"><span>预测偏差 Bias</span><strong className={summary.bias_4w > 2 ? 'is-warn' : summary.bias_4w < -2 ? 'is-risk' : 'is-ok'}>{summary.bias_4w > 0 ? '+' : ''}{summary.bias_4w}% · {summary.bias_state}</strong></div>
        <div className="v3-scope-item"><span>人工干预增值 FVA</span><strong>{summary.fva != null ? `${summary.fva >= 0 ? '+' : ''}${summary.fva} pt` : '待核验'}</strong></div>
        <button type="button" className="v3-scope-item is-action" onClick={() => void openEvents()}>
          <span>待确认商业活动</span><strong>{scopePending} 条 <i>→</i></strong>
        </button>
      </section>

      <div className="v3-demand-grid">
        <aside className="card v3-tree-card">
          <div className="card-head">
            <h3 className="card-title">商品与层级筛选（Middle-Out）</h3>
            <span className="v3-count">{visibleSkuIds.size} SKU</span>
          </div>
          <input
            className="text-input v3-tree-search"
            placeholder="搜索商品 / 编码 / 分仓"
            value={treeSearch}
            onChange={(e) => setTreeSearch(e.target.value)}
          />
          <div className="v3-tree-filters">
            <button className={`seg-btn ${treeFilter === 'all' ? 'active' : ''}`} onClick={() => setTreeFilter('all')}>全部</button>
            <button className={`seg-btn ${treeFilter === 'exception' ? 'active' : ''}`} onClick={() => setTreeFilter('exception')}>待处理异常</button>
            <button className={`seg-btn ${treeFilter === 'highbias' ? 'active' : ''}`} onClick={() => setTreeFilter('highbias')}>仅看高偏差</button>
          </div>
          <div className="v3-tree" role="tree">
            {renderNode(scope.tree, 0)}
          </div>
          <div className="v3-tree-foot">
            <span>WAPE &gt; 15% 标红 · 红点=待确认活动</span>
            <span>{riskCount} 个异常 SKU</span>
          </div>
        </aside>

        <section className="card v3-forecast-card">
          <div className="card-head">
            <div>
              <h3 className="card-title">{rollingWindow} 周滚动需求预测曲线</h3>
              <p className="v3-chart-subtitle">历史白区 / 未来浅蓝区 · 缺货还原 · 基线 · 共识 · P10–P90 · 商业活动 · 单位：{displayUnit}</p>
            </div>
            <button className="btn btn-sm btn-soft" onClick={() => setLedgerOpen(true)}>为什么是这个数</button>
          </div>
          <div className="v3-legend">
            <span><i className="is-sales" />实际销量</span>
            <span><i className="is-restored" />缺货还原需求</span>
            <span><i className="is-baseline" />系统统计基线</span>
            <span><i className="is-consensus" />最终共识预测</span>
            <span><i className="is-band" />P10–P90</span>
            <span><i className="is-dot" />商业活动</span>
          </div>
          <div className="v3-demand-chart">
            <div className="v3-yaxis-unit">单位：{displayUnit}</div>
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartData} margin={{ top: 30, right: 20, left: 8, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                {firstHistory && lastHistory && (
                  <ReferenceArea x1={firstHistory.label} x2={lastHistory.label} fill="#FFFFFF" fillOpacity={1} ifOverflow="extendDomain" />
                )}
                {firstForecast && lastForecast && (
                  <ReferenceArea x1={firstForecast.label} x2={lastForecast.label} fill="#EFF6FF" fillOpacity={1} ifOverflow="extendDomain" />
                )}
                <XAxis dataKey="label" tick={{ fontSize: 10.5, fill: '#64748b' }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} minTickGap={8} />
                <YAxis domain={[0, (m: number) => niceAxisUpper(m)]} tick={{ fontSize: 10.5, fill: '#64748b' }} tickFormatter={(v: number) => formatQtyAxis(v)} tickLine={false} axisLine={false} width={52} />
                <Tooltip content={chartTooltip} cursor={{ stroke: '#7c3aed', strokeDasharray: '3 3' }} />
                <Area isAnimationActive={false} type="monotone" dataKey="band" name="P10–P90" fill="#c4b5fd" fillOpacity={0.28} stroke="none" />
                <Line isAnimationActive={false} type="monotone" dataKey="actual" name="实际销量" stroke="#1e293b" strokeWidth={2.3} dot={false} connectNulls={false} />
                <Line isAnimationActive={false} type="monotone" dataKey="restored" name="缺货还原需求" stroke="#94a3b8" strokeWidth={1.8} strokeDasharray="6 4" dot={false} connectNulls={false} />
                <Line isAnimationActive={false} type="monotone" dataKey="baseline" name="系统统计基线" stroke="#2563eb" strokeWidth={1.7} strokeDasharray="5 4" dot={false} connectNulls={false} />
                <Line
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="consensus"
                  name="最终共识预测"
                  stroke="#6d28d9"
                  strokeWidth={2.6}
                  dot={(props) => {
                    const point = props.payload as ChartPoint | undefined;
                    const cx = Number(props.cx || 0);
                    const cy = Number(props.cy || 0);
                    if (!point || point.activityCount <= 0) return <g />;
                    return (
                      <g className="v3-activity-dot" onClick={() => setSelectedWeek(point.key)}>
                        <circle cx={cx} cy={cy} r={6} fill="#f59e0b" stroke="#fff" strokeWidth={2} />
                      </g>
                    );
                  }}
                />
                {firstForecast && (
                  <ReferenceLine x={firstForecast.label} stroke="#f97316" strokeWidth={1.8} strokeDasharray="4 4" label={{ value: '今日（预测起点）', position: 'top', fill: '#c2410c', fontSize: 10, fontWeight: 700 }} />
                )}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <div className="v3-phase-strip">
            <span className="is-history">历史实绩（近 {histN} 周）</span>
            <span className="is-future">未来预测与计划（未来 {futureN} 周）</span>
          </div>
          <div className="v3-demand-chart-foot">
            <span>当前范围：<strong>{scopedLabel}</strong> · {scopedRow ? `优选模型 ${scopedRow.selected_model || detail?.model_selection?.selected_model || 'LightGBM'}` : '集团组合预测'}</span>
            <span>未来 {futureN} 周共识 <strong>{fmtNum(forecastPoints.reduce((acc, p) => acc + Number(p.consensus || 0), 0), 0)} {displayUnit}</strong></span>
          </div>
        </section>
      </div>

      <section className="card v3-consensus-card">
        {/* 阶段一：净需求与交期倒推可调参数条 */}
        <div className="v3-netreq-bar">
          <div className="v3-netreq-title">
            <strong>净需求与交期倒推</strong>
            <small>净生产需求 = max(0, 共识/实单 − 当前可用库存 + 安全库存) · 最晚完工日 = 客户交期 − 物流提前期</small>
          </div>
          <div className="v3-netreq-controls">
            <label className="v3-netreq-field">
              <span>安全库存水位</span>
              <input
                type="number"
                min={0}
                max={30}
                step={1}
                value={ssDays}
                onChange={(e) => setSsDays(Math.max(0, Math.min(30, Number(e.target.value) || 0)))}
              />
              <em>天</em>
            </label>
            <label className="v3-netreq-field">
              <span>物流运输提前期</span>
              <input
                type="number"
                min={0}
                max={10}
                step={1}
                value={transitDays}
                onChange={(e) => setTransitDays(Math.max(0, Math.min(10, Number(e.target.value) || 0)))}
              />
              <em>天</em>
            </label>
            <div className="v3-netreq-stat tnum">
              <span>净缺口汇总</span>
              <strong>{fmtNum(netReq?.total_net_qty ?? 0, 0)} 箱</strong>
            </div>
            <div className="v3-netreq-stat tnum">
              <span>待排产工单池</span>
              <strong>{netReq?.pending_order_count ?? 0} 笔</strong>
            </div>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={busy === 'publish'}
              onClick={() => void handlePublish()}
            >
              {busy === 'publish' ? '生成中…' : '生成待排产工单池 → APS'}
            </button>
          </div>
        </div>

        <div className="card-head">
          <div>
            <h3 className="card-title">产销共识调整矩阵（S&amp;OP 需求协同表）</h3>
            <p className="v3-chart-subtitle">点击任意周次切换下方需求构成拆解 · 底部两行实时联动 APS 排产回传与产销缺口</p>
          </div>
          <div className="v3-consensus-actions">
            {board.previous_version && <span className="v3-count">对比上一版 {board.previous_version}</span>}
            <button className="btn btn-sm btn-soft" disabled={busy === 'split'} onClick={() => void handleSplit()}>
              {busy === 'split' ? '拆分中…' : '确认并自动拆分至下级 SKU'}
            </button>
          </div>
        </div>
        <div className="tbl-wrap v3-matrix-wrap">
          <table className="tbl v3-matrix">
            <thead>
              <tr>
                <th className="v3-matrix-label">指标 / 周次</th>
                {board.matrix.map((row) => (
                  <th key={row.week_start} className={row.week_start === selectedWeek ? 'is-selected' : ''} onClick={() => setSelectedWeek(row.week_start)}>
                    {row.week_label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <tr>
                <td className="v3-matrix-label">去年同期实绩（YoY）</td>
                {board.matrix.map((row) => <td key={row.week_start}>{row.yoy_qty == null ? '—' : fmtNum(row.yoy_qty, 0)}</td>)}
              </tr>
              <tr>
                <td className="v3-matrix-label">系统统计基线预测</td>
                {board.matrix.map((row) => <td key={row.week_start}>{fmtNum(row.baseline_qty, 0)}</td>)}
              </tr>
              <tr>
                <td className="v3-matrix-label">已确认活动净增量</td>
                {board.matrix.map((row) => <td key={row.week_start} className={row.activity_qty !== 0 ? 'is-up' : ''}>{fmtSignedQty(row.activity_qty)}</td>)}
              </tr>
              <tr>
                <td className="v3-matrix-label">销售申报目标</td>
                {board.matrix.map((row) => <td key={row.week_start}>{fmtNum(row.sales_target_qty, 0)}</td>)}
              </tr>
              <tr className="is-consensus">
                <td className="v3-matrix-label">最终共识预测 <span className="v3-edit-hint">可编辑</span></td>
                {board.matrix.map((row) => (
                  <td key={row.week_start} className={row.week_start === selectedWeek ? 'is-selected' : ''}>
                    <input
                      type="number"
                      className="v3-cell-input tnum"
                      value={draftCell[row.week_start] ?? Math.round(row.consensus_qty)}
                      onChange={(e) => setDraftCell((prev) => ({ ...prev, [row.week_start]: e.target.value }))}
                      onBlur={() => void commitCell(row)}
                      onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
                      disabled={archived || busy === `cell-${row.week_start}`}
                    />
                  </td>
                ))}
              </tr>
              <tr>
                <td className="v3-matrix-label">较上周发布版变动（Diff vs {board.previous_version || 'v0.9'}）</td>
                {board.matrix.map((row) => (
                  <td key={row.week_start} className={row.diff_qty > 0 ? 'is-up' : row.diff_qty < 0 ? 'is-down' : ''}>
                    {fmtSignedQty(row.diff_qty)}
                  </td>
                ))}
              </tr>
              {(() => {
                const scopeApsByWk = (ws: string, row: MatrixRow): number => {
                  if (!selectedNode || selectedNode.level === 'root') {
                    return Number(row.aps_scheduled_qty ?? 0);
                  }
                  if (selectedNode.level === 'category') {
                    return Number(board.aps_feedback_by_cat?.[selectedNode.label]?.[ws] ?? 0);
                  }
                  const sid = skuOfNode(selectedNode.id);
                  return Number(board.aps_feedback_by_sku?.[sid]?.[ws] ?? 0) * nodeRatio;
                };
                const scopeDemByWk = (ws: string, row: MatrixRow): number => {
                  if (!selectedNode || selectedNode.level === 'root') return row.consensus_qty;
                  const pt = chartData.find((c) => c.key === ws && c.phase === 'forecast');
                  if (pt && pt.consensus != null && metric === 'qty') return pt.consensus;
                  const rawSum = scope.flat_forecast
                    .filter((r) => r.week_start === ws && nodeFilter(r))
                    .reduce((acc, r) => acc + r.current_qty, 0);
                  return Math.round(rawSum * nodeRatio);
                };
                return (
                  <>
                    <tr className="is-aps-feedback">
                      <td className="v3-matrix-label">
                        实际可排产（APS 回传）
                        <button type="button" className="v3-inline-jump" onClick={() => navigate('/aps')}>去排产 →</button>
                      </td>
                      {board.matrix.map((row) => (
                        <td key={row.week_start} className="tnum">
                          <strong>{fmtNum(scopeApsByWk(row.week_start, row), 0)}</strong>
                        </td>
                      ))}
                    </tr>
                    <tr className="is-supply-gap">
                      <td className="v3-matrix-label">
                        产销缺口（实际排产 − 共识需求）
                        <button type="button" className="v3-inline-jump" onClick={() => navigate('/sop')}>去调拨 →</button>
                      </td>
                      {board.matrix.map((row) => {
                        const gap = Math.round(scopeApsByWk(row.week_start, row) - scopeDemByWk(row.week_start, row));
                        return (
                          <td
                            key={row.week_start}
                            className={`tnum ${gap < 0 ? 'is-gap-neg' : 'is-gap-ok'}`}
                            title={gap < 0 ? `供给缺口 ${fmtNum(gap, 0)}，建议前往库存调拨或 APS 加班/提速` : '产能满足共识需求'}
                          >
                            {gap > 0 ? `+${fmtNum(gap, 0)}` : fmtNum(gap, 0)}
                          </td>
                        );
                      })}
                    </tr>
                  </>
                );
              })()}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card v3-blocks-card">
        <div className="card-head">
          <div>
            <h3 className="card-title">当前选中周活动与需求构成拆解（Demand Building Blocks）</h3>
            <p className="v3-chart-subtitle">{formulaBlock ? `${formatWeekRange(formulaBlock.week_start, anchorYear)} · 共识会口径` : '请选择周次'}</p>
          </div>
          {formulaBlock && (
            <span className={`v3-closed-pill ${formulaBlock.formula_closed ? 'is-ok' : 'is-risk'}`}>
              {formulaBlock.formula_closed ? '✓ 等式严格闭合' : '× 等式存在尾差'}
            </span>
          )}
        </div>
        {formulaBlock ? (
          <div className="v3-blocks-grid">
            <div className="v3-formula-side">
              <div className="v3-formula">
                <div className="v3-formula-term is-base"><span>基础自然需求</span><strong>{fmtNum(formulaBlock.base_qty, 0)}</strong></div>
                <b>+</b>
                <div className="v3-formula-term is-season"><span>季节性系数</span><strong>{fmtSignedQty(formulaBlock.seasonal_qty)}</strong></div>
                <b>+</b>
                <div className="v3-formula-term is-activity"><span>已确认商业活动</span><strong>{fmtSignedQty(formulaBlock.activity_qty)}</strong></div>
                <b>−</b>
                <div className="v3-formula-term is-pull"><span>促后透支</span><strong>{fmtNum(formulaBlock.pullforward_qty, 0)}</strong></div>
                <b>=</b>
                <div className="v3-formula-term is-total"><span>共识预测</span><strong>{fmtNum(formulaBlock.consensus_qty, 0)}</strong></div>
              </div>
              <div className="v3-formula-note">
                <span>等式：{formulaBlock.formula}</span>
                <span>人工编辑共识时，差额自动归入季节性修正，保证恒等闭合。</span>
              </div>
              <div className="v3-week-tabs">
                {board.blocks.map((b) => (
                  <button key={b.week_start} className={`v3-week-tab ${b.week_start === selectedWeek ? 'active' : ''}`} onClick={() => setSelectedWeek(b.week_start)}>
                    {b.week_label}
                  </button>
                ))}
              </div>
            </div>
            <div className="v3-activity-side">
              <div className="v3-activity-head">
                <strong>当周商业活动明细</strong>
                <span>{selectedActivities.length} 条 · 纳入后实时重算</span>
              </div>
              <div className="v3-activity-list">
                {selectedActivities.map((a) => (
                  <div className={`v3-activity-item ${a.included ? 'is-included' : a.ignored ? 'is-ignored' : ''}`} key={activityId(a)}>
                    <div className="v3-activity-main">
                      <span className="v3-activity-type">{a.event_type}</span>
                      <strong>{a.reason || a.event_type}</strong>
                      <small>{a.sku_name} · {a.event_id} · 来源 {a.source || '—'}</small>
                    </div>
                    <span className={`v3-activity-delta ${a.delta_qty >= 0 ? 'is-up' : 'is-down'}`}>{fmtSignedQty(a.delta_qty)}</span>
                    <div className="v3-activity-actions">
                      <button type="button" className="btn btn-sm btn-primary" disabled={busy === a.event_id || a.included || a.ignored} onClick={() => void handleDecision(a, 'adopt')}>
                        {a.included ? '已纳入' : '纳入预测'}
                      </button>
                      <button type="button" className="btn btn-sm" disabled={busy === a.event_id || a.ignored} onClick={() => void handleDecision(a, 'reject')}>
                        {a.ignored ? '已忽略' : '忽略'}
                      </button>
                    </div>
                  </div>
                ))}
                {!selectedActivities.length && <div className="empty-state">当周无商业活动，需求构成仅含基础自然需求与季节性。</div>}
              </div>
            </div>
          </div>
        ) : <div className="empty-state">请选择周次</div>}
      </section>

      {simState.active && (
        <div className="v3-sim-note">
          全站平行推演中：当前页共识与曲线仍为正式版本，推演结果在顶部橙色横幅统一发布。
          <button className="btn btn-sm btn-soft" onClick={openGlobalSim}>查看推演草稿 →</button>
        </div>
      )}

      <SlideDrawer open={eventsOpen} onClose={() => setEventsOpen(false)} title="待确认商业活动" subtitle={`需求侧待审 ${eventRows.length} 条 · 产线超载/缺料等供给侧异常不在本清单`} width={520}>
        <div className="v3-event-drawer">
          {eventLoading ? <div className="empty-state">加载中…</div> : eventRows.length === 0 ? <div className="empty-state">暂无待确认需求侧活动</div> : eventRows.map((a) => (
            <div className="v3-event-drawer-item" key={a.event_id}>
              <div className="v3-event-drawer-head"><span className="pill pill-warn">{a.event_type}</span><strong>{a.event_id}</strong><span>{fmtSignedQty(a.total_impact)}</span></div>
              <div className="v3-event-drawer-sku">{a.sku_name} · {a.sku_id} · {a.owner || '—'}</div>
              <p>{a.reason}</p>
              <div className="v3-event-drawer-actions">
                <button className="btn btn-sm btn-primary" onClick={() => void handleDecision(a, 'adopt').then(() => setEventRows((rows) => rows.filter((x) => x.event_id !== a.event_id)))}>纳入预测</button>
                <button className="btn btn-sm" onClick={() => void handleDecision(a, 'reject').then(() => setEventRows((rows) => rows.filter((x) => x.event_id !== a.event_id)))}>忽略</button>
              </div>
            </div>
          ))}
        </div>
      </SlideDrawer>

      <SlideDrawer open={ledgerOpen} onClose={() => setLedgerOpen(false)} title={scopedRow ? `${scopedRow.sku_name} · 为什么是这个数` : `${scopedLabel} · 为什么是这个数`} subtitle={scopedRow ? `${scopedRow.sku_id} · ${scopedRow.category} · 未来 12 周` : `${ledgerRows.length} 个 SKU 聚合 · 未来 12 周 · Middle-Out 汇总`} width={500}>
        {scopedRow ? (
          <div className="v3-ledger">
            <div className="v3-ledger-head">
              <div><span>历史统计基线</span><strong>{fmtNum(scopedRow.baseline_12w, 0)}</strong></div>
              <div><span>季节与因子贡献</span><strong>{fmtSignedQty(scopedRow.factor_12w)}</strong></div>
              <div><span>已采纳商业活动</span><strong>{fmtSignedQty(scopedRow.event_12w)}</strong></div>
              <div className="is-total"><span>最终预测</span><strong>{fmtNum(scopedRow.current_12w, 0)} {scopedRow.unit}</strong></div>
            </div>
            <div className="v3-ledger-formula">基线 + 因子 + 活动 = {fmtNum(scopedRow.baseline_12w + scopedRow.factor_12w + scopedRow.event_12w, 0)}</div>
            <div className="v3-ledger-meta">
              <span>优选模型 <strong>{scopedRow.selected_model || 'LightGBM'}</strong></span>
              <span>WAPE <strong>{scopedRow.wape_with_events ?? scopedRow.wape_baseline ?? '—'}%</strong></span>
              <span>FVA <strong>{scopedRow.fva != null ? `${scopedRow.fva >= 0 ? '+' : ''}${scopedRow.fva} pt` : '待核验'}</strong></span>
            </div>
            <div className="v3-ledger-note">历史区间与标题分栏展示：数据版本 {overview.version} · 影响周 {board.weeks[0] ? `${weekLabel(board.weeks[0])} 起` : '—'}；工厂停机、设备检修与原料缺料属于供应侧问题，不会写入需求预测。</div>
          </div>
        ) : (
          <div className="v3-ledger">
            <div className="v3-ledger-head">
              <div><span>历史统计基线</span><strong>{fmtNum(ledgerBase, 0)}</strong></div>
              <div><span>季节与因子贡献</span><strong>{fmtSignedQty(ledgerFactor)}</strong></div>
              <div><span>已采纳商业活动</span><strong>{fmtSignedQty(ledgerEvent)}</strong></div>
              <div className="is-total"><span>聚合最终预测</span><strong>{fmtNum(ledgerTotal, 0)}</strong></div>
            </div>
            <div className="v3-ledger-formula">基线 + 因子 + 活动 = {fmtNum(ledgerBase + ledgerFactor + ledgerEvent, 0)}</div>
            <div className="v3-ledger-meta">
              <span>审阅范围 <strong>{scopedLabel}</strong></span>
              <span>SKU <strong>{ledgerRows.length}</strong></span>
              <span>WAPE <strong>{scopeWape}%</strong></span>
              <span>FVA <strong>{summary.fva != null ? `${summary.fva >= 0 ? '+' : ''}${summary.fva} pt` : '待核验'}</strong></span>
            </div>
            <div className="v3-ledger-section">
              <h4>Top 3 贡献 SKU</h4>
              <div className="v3-ledger-list">
                {ledgerTop.map((s) => (
                  <button type="button" className="v3-ledger-row" key={`top-${s.sku_id}`} onClick={() => openLedgerSku(s.sku_id)}>
                    <span className="v3-ledger-sku"><strong>{s.sku_name}</strong><small>{s.sku_id} · {s.category}</small></span>
                    <span className="v3-ledger-value">{fmtNum(s.current_12w, 0)}<em>{s.demand_class}</em></span>
                    <i>查看 →</i>
                  </button>
                ))}
              </div>
            </div>
            <div className="v3-ledger-section">
              <h4>Top 3 异常 SKU</h4>
              <div className="v3-ledger-list">
                {ledgerAnomalies.length ? ledgerAnomalies.map((s) => (
                  <button type="button" className="v3-ledger-row is-warn" key={`risk-${s.sku_id}`} onClick={() => openLedgerSku(s.sku_id)}>
                    <span className="v3-ledger-sku"><strong>{s.sku_name}</strong><small>{s.risk_reason}</small></span>
                    <span className="v3-ledger-value">{s.wape_with_events ?? s.wape_baseline ?? 0}%<em>WAPE</em></span>
                    <i>查看 →</i>
                  </button>
                )) : <div className="empty-state">当前范围无高偏差异常 SKU</div>}
              </div>
            </div>
            <div className="v3-ledger-note">聚合口径：先由 SPU 共识预测汇总到{selectedNode?.level === 'category' ? '品类' : '集团'}，贡献排名按未来 12 周预测总量；异常按待审活动数与 WAPE 降序。点击任意 SKU 可下钻查看白盒账单。</div>
          </div>
        )}
      </SlideDrawer>
    </div>
  );
}