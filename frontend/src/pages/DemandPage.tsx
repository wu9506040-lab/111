import { useEffect, useMemo, useRef, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Area, CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceLine,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { apiGet, apiPost, exportDownloadUrl, fmtNum } from '../api/client';
import {
  BalancedChartPoint, ChartLegendBar, ChartTooltipCard, ChartViewBox, PredictionStartPill, RawWeeklyPoint,
  TimeGranularity, TooltipRow, buildBalancedTimeSeries, fmtSignedQty, formatQtyAxis, niceAxisUpper,
} from '../components/ChartUtils';
import {
  EventPointItem, EventWeekImpact, SalesEvent, buildEventAttribution, buildEventBarItems,
  compactEventReason, compactEventSummary, factorReason,
} from '../components/eventAttribution';
import { SlideDrawer } from '../components/SlideDrawer';
import { useAppContext } from '../store/AppContext';

interface DemandSkuRow {  sku_id: string; sku_name: string; category: string; main_line: string; unit: string; status: string;
  demand_class: string; selected_model: string;
  hist_12w: number; baseline_12w: number; factor_12w: number; event_12w: number; current_12w: number;
  wape_baseline: number | null; wape_with_events: number | null; fva: number | null;
  pending_events: number; adopted_events: number; risk_level: string; risk_reason: string;
}

interface DemandOverview {
  version: string;
  kpis: {
    baseline_wape: number; adjusted_wape: number | null; fva: number | null; fva_negative_skus: number;
    forecast_12w_total: number; event_impact_total: number; adopted_events: number;
    pending_events: number; intercepted_events: number;
  };
  skus: DemandSkuRow[];
}

type SalesEventRow = SalesEvent;

interface SkuDetail {  sku: { sku_id: string; sku_name: string; category: string; main_line: string; unit: string; status: string; demand_class?: string };
  history: { week_start: string; actual_qty: number | null; stockout_days: number }[];
  forecast: {
    week_start: string; baseline_qty: number; factor_qty: number; event_qty: number;
    current_qty: number; ci_lower: number; ci_upper: number; threshold_flag: string;
  }[];
  events?: SalesEventRow[];
  model_selection: {
    selected_model: string; wape_baseline: number | null; wape_with_events: number | null; fva: number | null;
    runner_up_model?: string; runner_up_wape?: number | null; selection_reason?: string; degrade_note?: string;
  } | null;
}

interface DemandChartPoint extends BalancedChartPoint {
  simForecast: number | null;
  eventItems: EventPointItem[];
}

interface DemandDotProps {
  cx?: number;
  cy?: number;
  payload?: DemandChartPoint;
}

const rowStyle: CSSProperties = { display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' };
const betweenStyle: CSSProperties = { ...rowStyle, justifyContent: 'space-between' };
const noteStyle: CSSProperties = { fontSize: 12, color: '#475569', lineHeight: 1.6 };

const riskPill = (level: string) =>
  level === '高' ? 'pill pill-risk' : level === '中' ? 'pill pill-warn' : 'pill pill-ok';

function stampToSeconds(raw?: string): string {
  if (!raw) return '—';
  const s = raw.replace('T', ' ').slice(0, 19);
  return s.length === 16 ? `${s}:00` : s;
}

function stampToShort(raw?: string): string {
  const full = stampToSeconds(raw);
  if (full === '—') return full;
  return full.length >= 16 ? full.slice(5, 16) : full;
}

/** 单品模拟只缩放命中的 SKU；全公司模拟才允许所有 SKU 共用比例。 */
function skuSimRatio(
  draft: Record<string, unknown> | null | undefined,
  skuId: string,
  demandAffected: boolean,
  companyRatio: number,
): number {
  if (!demandAffected || !draft) return 1;
  if (draft.scope === 'sku') {
    return draft.sku_id === skuId ? 1 + Number(draft.pct || 0) / 100 : 1;
  }
  if (draft.scope === 'company') return companyRatio;
  return 1;
}

export default function DemandPage() {
  const [searchParams] = useSearchParams();
  const {
    meta, version, setVersion, factory, selectedSku, setSelectedSku, refreshTick, refreshAll,
    pushToast, currentUser, simState, openGlobalSim, runGlobalSimEvent,
  } = useAppContext();

  const [overview, setOverview] = useState<DemandOverview | null>(null);
  const [detail, setDetail] = useState<SkuDetail | null>(null);
  const [view, setView] = useState<'trend' | 'batch'>('trend');
  const [granularity, setGranularity] = useState<TimeGranularity>('month');
  const [filter, setFilter] = useState<'risk' | 'all'>('risk');
  const [search, setSearch] = useState('');
  const [predicting, setPredicting] = useState(false);
  const [manualStamp, setManualStamp] = useState('');
  const [ledgerSku, setLedgerSku] = useState<DemandSkuRow | null>(null);
  const [ledgerEvents, setLedgerEvents] = useState<SalesEventRow[]>([]);
  const [ledgerEventsLoading, setLedgerEventsLoading] = useState(false);
  const [skuDrawerOpen, setSkuDrawerOpen] = useState(false);
  const [hoverEventKey, setHoverEventKey] = useState('');
  const [simEdits, setSimEdits] = useState<Record<string, number>>({});
  const [adjustMode, setAdjustMode] = useState<'pct' | 'qty'>('pct');
  const [adjustValue, setAdjustValue] = useState('20');
  const [simRunning, setSimRunning] = useState(false);
  const [syncingBatch, setSyncingBatch] = useState(false);
  const [eventsOpen, setEventsOpen] = useState(false);
  const [eventRows, setEventRows] = useState<SalesEventRow[]>([]);
  const [eventLoading, setEventLoading] = useState(false);
  const [eventTab, setEventTab] = useState<'pending' | 'adopted'>('pending');
  const [eventBusy, setEventBusy] = useState('');
  const [newEvent, setNewEvent] = useState({ sku_id: '', event_type: '促销', reason: '', weeks: 4 });
  const [eventDraft, setEventDraft] = useState<{ weeks: EventWeekImpact[]; event_type: string; total: number } | null>(null);
  const urlIntentHandled = useRef(false);

  const horizonWeeks = granularity === 'week' ? 12 : 27;
  const activeVersion = meta?.enterprise.active_version || '';
  const effectiveVersion = version || overview?.version || activeVersion;
  const readonly = Boolean(activeVersion && effectiveVersion && effectiveVersion !== activeVersion);
  const simActive = simState.active;
  const simDemand = simActive && simState.affected.demand;
  const diff = simState.result?.diff;
  const simRatio = simDemand && diff && diff.old_forecast_sum > 0 ? diff.new_forecast_sum / diff.old_forecast_sum : 1;

  /** 当前页面统一从全局草稿取数：只有命中当前 SKU 时才返回非 1 比例。 */
  const ratioForSku = (skuId: string) =>
    skuSimRatio(simState.result?.demand_draft, skuId, simDemand, simRatio);

  useEffect(() => {
    let alive = true;
    apiGet<DemandOverview>('/demand/overview', { version: version || undefined, factory, mode: 'adj' })
      .then((ov) => { if (alive) setOverview(ov); })
      .catch((e) => { if (alive) pushToast('err', `需求总览加载失败：${(e as Error).message}`); });
    return () => { alive = false; };
  }, [version, factory, refreshTick, pushToast]);

  useEffect(() => {
    if (!selectedSku && overview?.skus.length) setSelectedSku(overview.skus[0].sku_id);
  }, [overview, selectedSku, setSelectedSku]);

  useEffect(() => {
    if (!selectedSku) return;
    let alive = true;
    apiGet<SkuDetail>(`/demand/skus/${selectedSku}`, { version: version || undefined, horizon_weeks: horizonWeeks })
      .then((res) => { if (alive) setDetail(res); })
      .catch(() => { /* 切换瞬态忽略 */ });
    return () => { alive = false; };
  }, [selectedSku, version, horizonWeeks, refreshTick]);

  useEffect(() => { setManualStamp(''); }, [effectiveVersion]);
  useEffect(() => { if (!simActive) setSimEdits({}); }, [simActive]);
  useEffect(() => { setHoverEventKey(''); }, [selectedSku, granularity]);

  /** 批量表格的因子+事件列需要全量事件摘要，页面加载即静默拉取。 */
  useEffect(() => {
    void refreshEvents(false);
  }, [refreshTick]);

  /** 白盒抽屉中的“逐条已采纳事件”按当前被点击 SKU 拉取，避免串 SKU。 */
  useEffect(() => {
    if (!ledgerSku?.sku_id) {
      setLedgerEvents([]);
      setLedgerEventsLoading(false);
      return;
    }
    let alive = true;
    setLedgerEventsLoading(true);
    apiGet<SalesEventRow[]>('/demand/events', { sku_id: ledgerSku.sku_id, status: '已采纳' })
      .then((rows) => { if (alive) setLedgerEvents(rows); })
      .catch(() => { if (alive) setLedgerEvents([]); })
      .finally(() => { if (alive) setLedgerEventsLoading(false); });
    return () => { alive = false; };
  }, [ledgerSku?.sku_id, refreshTick]);

  useEffect(() => {
    if (!overview || urlIntentHandled.current) return;
    if (searchParams.get('openEvents') === '1') {
      urlIntentHandled.current = true;
      void openEventsDrawer();
    }
  }, [overview, searchParams]);

  const selectedRow = useMemo(() => overview?.skus.find((s) => s.sku_id === selectedSku) || null, [overview, selectedSku]);

  const visibleSkus = useMemo(() => {
    const kw = search.trim().toLowerCase();
    return (overview?.skus ?? []).filter((s) => {
      if (filter === 'risk' && s.risk_level === '低') return false;
      return !kw || `${s.sku_name}${s.sku_id}${s.category}`.toLowerCase().includes(kw);
    });
  }, [overview, filter, search]);

  const rawPoints = useMemo<RawWeeklyPoint[]>(() => {
    if (!detail) return [];
    return [
      ...detail.history.map((h) => ({ week: h.week_start, phase: 'history' as const, actual: Number(h.actual_qty || 0) })),
      ...detail.forecast.map((f) => ({
        week: f.week_start, phase: 'forecast' as const, forecast: f.current_qty, baseline: f.baseline_qty,
        ciLower: f.ci_lower, ciUpper: f.ci_upper,
      })),
    ];
  }, [detail]);

  const chartPoints = useMemo(() => buildBalancedTimeSeries(rawPoints, granularity, horizonWeeks), [rawPoints, granularity, horizonWeeks]);

  const chartEvents = useMemo(
    () => (detail?.events ?? []).filter((event) => event.status === '已采纳' || event.status === '待审核'),
    [detail],
  );
  const eventAttribution = useMemo(
    () => buildEventAttribution(chartEvents, chartPoints, granularity),
    [chartEvents, chartPoints, granularity],
  );
  const eventBarItems = useMemo(
    () => buildEventBarItems(chartEvents, chartPoints, granularity, 4),
    [chartEvents, chartPoints, granularity],
  );

  const chartData = useMemo<DemandChartPoint[]>(() => {
    const ratio = selectedSku
      ? skuSimRatio(simState.result?.demand_draft, selectedSku, simDemand, simRatio)
      : 1;
    const simOn = simDemand && ratio !== 1;
    const pts: DemandChartPoint[] = chartPoints.map((p) => ({
      ...p,
      simForecast: simOn && p.forecast != null ? Math.round(p.forecast * ratio) : null,
      eventItems: eventAttribution.get(p.key)?.items ?? [],
    }));
    const firstFc = pts.findIndex((p) => p.phase === 'forecast');
    if (simOn && firstFc > 0 && pts[firstFc - 1].actual != null) {
      pts[firstFc - 1].simForecast = Math.round(Number(pts[firstFc - 1].actual));
    }
    return pts;
  }, [chartPoints, eventAttribution, simDemand, simRatio, selectedSku, simState.result?.demand_draft]);

  const historyPoints = chartData.filter((p) => p.phase === 'history');
  const forecastPoints = chartData.filter((p) => p.phase === 'forecast');
  const firstHistory = historyPoints[0];
  const lastHistory = historyPoints[historyPoints.length - 1];
  const firstForecast = forecastPoints[0];
  const lastForecast = forecastPoints[forecastPoints.length - 1];
  const activeEventPoint = hoverEventKey ? chartData.find((p) => p.key === hoverEventKey) : undefined;

  const batchDelta = useMemo(() => {
    let changed = 0; let delta = 0;
    (overview?.skus ?? []).forEach((s) => {
      const v = simEdits[s.sku_id];
      if (v != null && v !== s.current_12w) { changed += 1; delta += v - s.current_12w; }
    });
    return { changed, delta };
  }, [overview, simEdits]);

  const publishedStamp = useMemo(
    () => (meta?.versions ?? []).find((v) => v.version === effectiveVersion)?.published_at || '',
    [meta, effectiveVersion]
  );
  const stamp = manualStamp || publishedStamp;
  const riskCount = (overview?.skus ?? []).filter((s) => s.risk_level !== '低').length;

  async function handleRunPipeline() {
    if (predicting) return;
    setPredicting(true);
    try {
      const res = await apiPost<{ version: string; version_name: string; computed_at: string; elapsed_ms: number; sku_count: number }>(
        '/demand/pipeline/run', { trigger_by: '需求页一键预测', actor: currentUser.display_name }
      );
      setManualStamp(stampToSeconds(res.computed_at));
      setVersion(res.version);
      refreshAll();
      pushToast('ok', `预测已重算：${res.version_name} · ${res.sku_count} 个 SKU · 耗时 ${(res.elapsed_ms / 1000).toFixed(1)} 秒`);
    } catch (e) {
      pushToast('err', `一键预测失败：${(e as Error).message}`);
    } finally {
      setPredicting(false);
    }
  }

  function commitSimEdit(skuId: string, val: number) {
    if (!simActive || !overview || Number.isNaN(val)) return;
    const next = { ...simEdits, [skuId]: val };
    setSimEdits(next);
    let changed = 0; let delta = 0;
    overview.skus.forEach((s) => {
      const v = next[s.sku_id];
      if (v != null && v !== s.current_12w) { changed += 1; delta += v - s.current_12w; }
    });
    pushToast('info', `已手调 ${changed} 个 SKU，12 周合计 ${fmtSignedQty(delta)}；请通过顶部模拟条统一发布生效`);
  }

  async function syncBatchEdits() {
    if (!overview || syncingBatch || batchDelta.changed === 0) return;
    const edits = overview.skus
      .map((s) => ({ row: s, value: simEdits[s.sku_id] }))
      .filter((x): x is { row: DemandSkuRow; value: number } => x.value != null && x.value !== x.row.current_12w);
    if (!edits.length) return;
    let text = '';
    if (edits.length === 1) {
      const { row, value } = edits[0];
      if (!row.current_12w) { pushToast('warn', '该 SKU 无有效预测基数，无法换算手调幅度'); return; }
      const pct = Math.round(((value - row.current_12w) / row.current_12w) * 1000) / 10;
      if (Math.abs(pct) < 0.05) { pushToast('info', '手调幅度不足 0.1%，无需同步模拟条'); return; }
      text = `${row.sku_name} 未来 12 周需求${pct >= 0 ? '上调' : '下调'}${Math.abs(pct)}%`;
    } else {
      const companyTotal = overview.kpis.forecast_12w_total;
      if (!companyTotal) { pushToast('warn', '公司预测总量为空，无法折算多 SKU 加权幅度'); return; }
      const pct = Math.round((batchDelta.delta / companyTotal) * 1000) / 10;
      if (Math.abs(pct) < 0.05) { pushToast('info', '多个 SKU 手调相互抵消，净变动不足 0.1%，无需同步'); return; }
      text = `全公司 未来 12 周需求${pct >= 0 ? '上调' : '下调'}${Math.abs(pct)}%`;
    }
    setSyncingBatch(true);
    try {
      const res = await runGlobalSimEvent(text);
      if (res) {
        openGlobalSim();
        pushToast('ok', `已将 ${edits.length} 个 SKU 的手调同步到模拟条：${text}`);
      }
    } finally {
      setSyncingBatch(false);
    }
  }

  async function handleSkuSim() {
    if (!selectedRow || simRunning) return;
    const v = Number(adjustValue);
    if (!v || Number.isNaN(v)) { pushToast('warn', '请先填写有效的调整幅度或目标量'); return; }
    let text = '';
    if (adjustMode === 'pct') {
      text = `${selectedRow.sku_name} 未来 12 周需求${v >= 0 ? '上调' : '下调'}${Math.abs(v)}%`;
    } else {
      const base = selectedRow.current_12w;
      if (!base || base <= 0) { pushToast('warn', '当前 SKU 无有效预测基数，请改用幅度调整'); return; }
      const pct = Math.round(((v - base) / base) * 1000) / 10;
      if (Math.abs(pct) < 0.05) { pushToast('info', '目标量与当前 12 周预测一致，无需推演'); return; }
      text = `${selectedRow.sku_name} 未来 12 周需求${pct >= 0 ? '上调' : '下调'}${Math.abs(pct)}%`;
    }
    setSimRunning(true);
    try {
      const res = await runGlobalSimEvent(text);
      if (res) pushToast('ok', `模拟已更新：12 周总量 ${fmtNum(res.diff.old_forecast_sum, 0)} → ${fmtNum(res.diff.new_forecast_sum, 0)}`);
    } catch (e) {
      pushToast('err', `模拟推演失败：${(e as Error).message}`);
    } finally {
      setSimRunning(false);
    }
  }

  /** 拉取全部销售事件（含逐周影响），供审批抽屉、归因条与批量表摘要使用。 */
  async function refreshEvents(notify = true) {
    setEventLoading(true);
    try {
      const rows = await apiGet<SalesEventRow[]>('/demand/events');
      setEventRows(rows);
      return rows;
    } catch (e) {
      if (notify) pushToast('err', `销售事件加载失败：${(e as Error).message}`);
      return [] as SalesEventRow[];
    } finally {
      setEventLoading(false);
    }
  }

  async function openEventsDrawer() {
    setEventsOpen(true);
    if (!newEvent.sku_id && overview?.skus.length) {
      setNewEvent((prev) => ({ ...prev, sku_id: overview.skus[0].sku_id }));
    }
    const rows = await refreshEvents();
    if (!rows.some((r) => r.status === '待审核')) setEventTab('adopted');
  }

  async function handleEventDecision(row: SalesEventRow, decision: 'adopt' | 'reject') {
    setEventBusy(row.event_id);
    try {
      const res = await apiPost<{ new_status: string; total_impact: number }>(
        `/demand/events/${row.event_id}/decision`,
        { decision, actor: currentUser?.display_name || '计划主管', notes: decision === 'adopt' ? '审批通过，纳入需求预测' : '审批驳回，不纳入预测' },
      );
      pushToast('ok', `${row.event_id} 已${res.new_status === '已采纳' ? '采纳' : '驳回'}（影响 ${fmtSignedQty(res.total_impact)}）`);
      await refreshEvents();
      refreshAll();
      pushToast('info', '数据已刷新：如需把事件增量写入预测版本，请点击顶部「一键预测」重算');
    } catch (e) {
      pushToast('err', `事件审批失败：${(e as Error).message}`);
    } finally {
      setEventBusy('');
    }
  }

  async function handleDraftEvent() {
    if (!newEvent.sku_id) { pushToast('warn', '请先选择 SKU'); return; }
    if (!newEvent.reason.trim()) { pushToast('warn', '必须填写业务原因（无原因事件会被规则 KB-008 拦截）'); return; }
    setEventBusy('draft');
    try {
      const res = await apiPost<{ event_type: string; weeks: EventWeekImpact[]; total_delta: number }>(
        '/demand/events/draft',
        { sku_id: newEvent.sku_id, reason: newEvent.reason.trim(), weeks: newEvent.weeks, version: version || undefined },
      );
      setEventDraft({ weeks: res.weeks || [], event_type: res.event_type, total: Number(res.total_delta || 0) });
      setNewEvent((prev) => ({ ...prev, event_type: res.event_type || prev.event_type }));
      pushToast('ok', `已生成影响草稿：${res.event_type} · 合计 ${fmtSignedQty(res.total_delta)}`);
    } catch (e) {
      pushToast('err', `影响测算失败：${(e as Error).message}`);
    } finally {
      setEventBusy('');
    }
  }

  async function handleSubmitEvent(autoAdopt: boolean) {
    if (!eventDraft || !newEvent.sku_id) return;
    setEventBusy('submit');
    try {
      const res = await apiPost<{ event_id: string; status: string; total_impact: number }>(
        '/demand/events',
        {
          sku_id: newEvent.sku_id,
          event_type: eventDraft.event_type || newEvent.event_type,
          reason: newEvent.reason.trim(),
          weekly_deltas: eventDraft.weeks.map((w) => ({ week_start: w.week_start, delta_qty: w.delta_qty })),
          owner: currentUser?.display_name || '计划员',
          source: '手动录入',
          auto_adopt: autoAdopt,
        },
      );
      pushToast('ok', `${res.event_id} 已提交（${res.status}）· 合计 ${fmtSignedQty(res.total_impact)}`);
      setEventDraft(null);
      setNewEvent((prev) => ({ ...prev, reason: '' }));
      await refreshEvents();
      refreshAll();
      pushToast('info', '数据已刷新：点击顶部「一键预测」可把已采纳事件重算进预测');
    } catch (e) {
      pushToast('err', `事件提交失败：${(e as Error).message}`);
    } finally {
      setEventBusy('');
    }
  }

  if (!overview) return <div className="empty-state"><div>正在加载需求预测数据…</div></div>;

  const k = overview.kpis;
  const simOld = diff?.old_forecast_sum ?? k.forecast_12w_total;
  const simNew = diff?.new_forecast_sum ?? k.forecast_12w_total;
  const accuracy = Math.round((100 - (k.adjusted_wape ?? k.baseline_wape)) * 10) / 10;
  const unit = detail?.sku.unit || selectedRow?.unit || '件';
  const selectedSimActive = Boolean(simDemand && selectedSku && ratioForSku(selectedSku) !== 1);

  /** 批量表“因子 + 事件修正”列的轻浮层摘要，只展示已纳入预测的已采纳事件。 */
  const batchEventTitle = (row: DemandSkuRow): string | undefined => {
    const rows = eventRows
      .filter((event) => event.sku_id === row.sku_id && event.status === '已采纳' && event.reason.trim())
      .sort((a, b) => Math.abs(b.total_impact) - Math.abs(a.total_impact))
      .slice(0, 2);
    return rows.length
      ? rows.map((event) => compactEventReason(event.reason, event.total_impact, row.unit)).join('；')
      : undefined;
  };

  function renderDemandDot(props: DemandDotProps, phase: 'history' | 'forecast') {
    const point = props.payload;
    if (!point || props.cx == null || props.cy == null) return <g />;
    const isActive = point.key === hoverEventKey;
    const adopted = point.eventItems.some((item) => item.status === '已采纳' && Math.abs(item.delta) >= 0.5);
    if (isActive || adopted) {
      const radius = isActive ? 7 : 5;
      return (
        <g>
          {isActive && <circle cx={props.cx} cy={props.cy} r={11} fill="#f59e0b" fillOpacity={0.2} />}
          <circle
            cx={props.cx}
            cy={props.cy}
            r={radius}
            fill="#f59e0b"
            stroke="#ffffff"
            strokeWidth={2}
            style={{ cursor: selectedRow ? 'pointer' : undefined }}
            onClick={() => { if (selectedRow) setLedgerSku(selectedRow); }}
          />
        </g>
      );
    }
    if (granularity !== 'month') return <g />;
    return (
      <circle
        cx={props.cx}
        cy={props.cy}
        r={3}
        fill={phase === 'history' ? '#1e293b' : '#7c3aed'}
        stroke="#ffffff"
        strokeWidth={1.2}
      />
    );
  }

  const kpiCards: { label: string; value: ReactNode; meta: ReactNode; badge?: boolean; badgeLabel?: string; onClick?: () => void; hint?: string }[] = [
    {
      label: '未来 12 周预测总量',
      badge: simDemand,
      value: (
        <>
          {simDemand ? (
            <>
              <span style={{ color: 'var(--muted)', fontSize: 15, textDecoration: 'line-through' }}>{fmtNum(simOld, 0)}</span>
              {' → '}{fmtNum(simNew, 0)}
            </>
          ) : fmtNum(k.forecast_12w_total, 0)} 件
        </>
      ),
      meta: <>与排产/模拟同口径 · 版本 {overview.version}{simDemand && <span style={{ color: '#b45309' }}>（推演估算）</span>}</>,
    },
    {
      label: '历史回测准确度',
      badge: k.fva_negative_skus > 0,
      badgeLabel: k.fva_negative_skus > 0 ? `FVA 负增值 ${k.fva_negative_skus}` : undefined,
      value: <>{accuracy}%</>,
      meta: (
        <>基线 WAPE {k.baseline_wape ?? '—'}% → 含事件 {k.adjusted_wape != null ? `${k.adjusted_wape}%` : '待实绩核验'} ·
          FVA {k.fva != null ? `${k.fva >= 0 ? '+' : ''}${k.fva} pt` : '待核验'}</>
      ),
    },
    {
      label: '异常 / 待关注 SKU',
      value: <>{riskCount} <span style={{ fontSize: 13, color: 'var(--muted)' }}>/ {overview.skus.length}</span></>,
      meta: <>高风险 {overview.skus.filter((s) => s.risk_level === '高').length} 款 · 负增值 {k.fva_negative_skus} 款</>,
    },
    {
      label: '销售事件',
      badge: k.pending_events > 0,
      badgeLabel: `待审 ${k.pending_events}`,
      value: <>{k.adopted_events} 条已采纳</>,
      meta: <>待审 {k.pending_events} · 拦截 {k.intercepted_events} · 净增量 {fmtSignedQty(k.event_impact_total)}</>,
      onClick: () => void openEventsDrawer(),
      hint: '打开销售事件审批抽屉',
    },
  ];

  return (
    <div>
      {/* 顶部工具栏 */}
      <div className="demand-toolbar">
        <div className="demand-toolbar-main">
          <span
            className={`pill ${simDemand ? 'pill-warn' : readonly ? '' : 'pill-ok'}`}
            style={readonly && !simDemand ? { background: '#f1f5f9', color: '#475569' } : undefined}
          >
            {simDemand ? '模拟变动中' : readonly ? '历史归档只读' : '当前执行版'}
          </span>
          <select className="ctx-select tnum demand-version" value={effectiveVersion} onChange={(e) => setVersion(e.target.value)}>
            {(meta?.versions?.length ? meta.versions : [{ version: overview.version, status: '已发布' }]).map((v) => (
              <option key={v.version} value={v.version}>版本 {v.version}（{v.status}）</option>
            ))}
          </select>
          <div className="seg-group">
            <button className={`seg-btn ${view === 'trend' ? 'active' : ''}`} onClick={() => setView('trend')}>单品趋势</button>
            <button className={`seg-btn ${view === 'batch' ? 'active' : ''}`} onClick={() => setView('batch')}>批量表格</button>
          </div>
          <div className="seg-group">
            <button className={`seg-btn ${granularity === 'month' ? 'active' : ''}`} onClick={() => setGranularity('month')}>按月</button>
            <button className={`seg-btn ${granularity === 'week' ? 'active' : ''}`} onClick={() => setGranularity('week')}>按周</button>
          </div>
          <div className="seg-group">
            <button className={`seg-btn ${filter === 'risk' ? 'active' : ''}`} onClick={() => setFilter('risk')}>只看异常</button>
            <button className={`seg-btn ${filter === 'all' ? 'active' : ''}`} onClick={() => setFilter('all')}>全部 SKU</button>
          </div>
        </div>
        <div className="demand-actions">
          <span className="demand-last-run tnum">上次预测 {stampToShort(stamp)}</span>
          <button className="btn btn-sm btn-primary" disabled={predicting} onClick={() => void handleRunPipeline()}>
            {predicting ? '重算中…' : '一键预测'}
          </button>
          <button className="btn btn-sm" onClick={() => void openEventsDrawer()} title="查看并审批待审销售事件">
            销售事件{k.pending_events > 0 ? ` · 待审 ${k.pending_events}` : ''}
          </button>
          <a className="btn btn-sm" style={{ textDecoration: 'none' }} href={exportDownloadUrl('forecast', factory, effectiveVersion)}>导出预测表</a>
          <button className="btn btn-sm btn-soft" onClick={openGlobalSim}>模拟调整预测</button>
        </div>
      </div>

      {readonly && (
        <div className="banner banner-warn" style={betweenStyle}>
          <span>正在查看历史归档版本 <strong>{effectiveVersion}</strong>，全页只读，不影响当前执行版 {activeVersion}。</span>
          <button className="btn btn-sm" onClick={() => setVersion(activeVersion)}>返回当前执行版</button>
        </div>
      )}

      {/* KPI 摘要 */}
      <div className="kpi-grid-4" style={{ marginBottom: 14 }}>
        {kpiCards.map((c) => (
          <div
            className={`kpi-card ${c.onClick ? 'is-clickable' : ''}`}
            key={c.label}
            role={c.onClick ? 'button' : undefined}
            tabIndex={c.onClick ? 0 : undefined}
            title={c.hint}
            onClick={c.onClick}
            onKeyDown={c.onClick ? (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); c.onClick?.(); } } : undefined}
          >
            <div className="kpi-label">
              {c.label}
              {c.badge && <span className={`pill ${c.badgeLabel ? 'pill-risk' : 'pill-warn'}`} style={{ marginLeft: 6 }}>{c.badgeLabel || '模拟'}</span>}
            </div>
            <div className="kpi-value tnum">{c.value}</div>
            <div className="kpi-meta">{c.meta}</div>
          </div>
        ))}
      </div>

      {view === 'trend' ? (
        <div className="grid-12">
          {/* 左：SKU 清单 */}
          <div className="card col-4">
            <div className="card-head">
              <h3 className="card-title">商品清单（{visibleSkus.length}）</h3>
              <input className="text-input demand-search" style={{ padding: '4px 8px' }} placeholder="搜名称 / 编码" value={search} onChange={(e) => setSearch(e.target.value)} />
            </div>
            <div className="list-stack" style={{ maxHeight: 468, overflowY: 'auto' }}>
              {visibleSkus.map((s) => (
                <div
                  key={s.sku_id}
                  className={`list-item clickable demand-sku-row ${s.sku_id === selectedSku ? 'is-selected' : ''} ${s.risk_level === '高' || (s.fva != null && s.fva < 0) ? 'is-watch' : ''}`}
                  title={`${s.sku_id} · ${s.category} · ${s.risk_reason}`}
                  style={{
                    borderColor: s.sku_id === selectedSku ? 'var(--brand)' : undefined,
                    background: s.sku_id === selectedSku ? 'var(--brand-soft)' : undefined,
                  }}
                  onClick={() => { setSelectedSku(s.sku_id); setSkuDrawerOpen(true); }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 700, fontSize: 12.5, color: 'var(--ink)' }}>{s.sku_name}</div>
                    <div className="demand-sku-badges">
                      <span className="demand-tag">ABC-XYZ · {s.demand_class || '未分级'}</span>
                      <span className="demand-tag is-model">{s.selected_model || '未选模'}</span>
                      {s.fva != null && s.fva < 0 && <span className="demand-tag is-negative">FVA {s.fva} pt</span>}
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--muted)' }}>12 周 {fmtNum(s.current_12w, 0)} {s.unit} · {s.risk_reason}</div>
                  </div>
                  <span className={riskPill(s.risk_level)}>{s.risk_level}</span>
                </div>
              ))}
              {!visibleSkus.length && <div className="empty-state">当前筛选下没有商品</div>}
            </div>
          </div>

          {/* 右：趋势图 */}
          <div className="col-8" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div className="card">
              <div className="card-head" style={{ alignItems: 'center' }}>
                <h3 className="card-title">
                  {detail?.sku.sku_name || selectedRow?.sku_name || '商品预测'} · 销量走势与预测
                  <span style={{ fontSize: 11, color: 'var(--muted)', marginLeft: 8, fontWeight: 500 }}>
                    {granularity === 'week' ? '未来 12 周' : '未来约 6 个月'} · 历史实绩 + 算法基线 + 生效预测
                  </span>
                </h3>
                <button className="btn btn-sm" disabled={!selectedRow} onClick={() => selectedRow && setLedgerSku(selectedRow)}>为什么是这个数</button>
              </div>
              <ChartLegendBar
                unitNote={`${unit} / ${granularity === 'week' ? '周' : '月'}`}
                items={[
                  { label: '历史实绩', color: '#1e293b', kind: 'line' },
                  { label: '算法基线', color: '#2563eb', kind: 'dashed' },
                  { label: '生效预测', color: '#7c3aed', kind: 'line' },
                  ...(selectedSimActive ? [{ label: '模拟预测', color: '#f59e0b', kind: 'line' as const }] : []),
                  ...(eventBarItems.length ? [{ label: '含业务事件', color: '#f59e0b', kind: 'dot' as const }] : []),
                  { label: '备货区间', color: '#ddd6fe', kind: 'band' },
                ]}
              />
              <div style={{ height: 296 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={chartData} margin={{ top: 32, right: 18, left: 6, bottom: 6 }}>
                    <defs>
                      <linearGradient id="demandHistGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#64748b" stopOpacity={0.2} />
                        <stop offset="100%" stopColor="#64748b" stopOpacity={0.02} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                    {firstHistory && lastHistory && (
                      <ReferenceArea
                        x1={firstHistory.axisLabel}
                        x2={lastHistory.axisLabel}
                        fill="#f1f5f9"
                        fillOpacity={0.78}
                        ifOverflow="extendDomain"
                        label={{ value: '历史实绩', position: 'insideTopLeft', fill: '#64748b', fontSize: 11, fontWeight: 600, dx: 4, dy: 2 }}
                      />
                    )}
                    {lastHistory && lastForecast && (
                      <ReferenceArea
                        x1={lastHistory.axisLabel}
                        x2={lastForecast.axisLabel}
                        fill="#3b82f6"
                        fillOpacity={0.075}
                        ifOverflow="extendDomain"
                        label={{ value: '未来预测区间 →', position: 'insideTopLeft', fill: '#4f46e5', fontSize: 11, fontWeight: 600, dx: 4, dy: 2 }}
                      />
                    )}
                    <XAxis dataKey="axisLabel" interval="preserveStartEnd" minTickGap={granularity === 'week' ? 22 : 16}
                      tick={{ fontSize: 11, fill: '#475569' }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} />
                    <YAxis domain={[0, (m: number) => niceAxisUpper(m)]} tick={{ fontSize: 11, fill: '#475569' }}
                      tickFormatter={(v: number) => formatQtyAxis(v)} tickLine={false} axisLine={false} width={52} />
                    <Tooltip
                      content={({ active, payload }) => {
                        if (!active || !payload || !payload.length) return null;
                        const pt = payload[0]?.payload as DemandChartPoint | undefined;
                        if (!pt) return null;
                        const isFc = pt.phase === 'forecast';
                        const momText = pt.momPct == null
                          ? '—'
                          : `MoM ${pt.momPct >= 0 ? '+' : ''}${pt.momPct.toFixed(1)}%`;
                        const adoptedEvents = pt.eventItems.filter((item) => item.status === '已采纳');
                        const eventNote = compactEventSummary(adoptedEvents, unit, 2);
                        const factorNote = eventNote ? null : factorReason(pt, granularity, unit);
                        const reasonNote = eventNote || factorNote || undefined;
                        const rows: TooltipRow[] = isFc
                          ? [
                              { label: '生效预测', value: `${fmtNum(pt.forecast || 0, 0)} ${unit}`, color: '#7c3aed', bold: true },
                              ...(pt.baseline != null ? [{ label: '算法基线', value: `${fmtNum(pt.baseline, 0)} ${unit}`, color: '#2563eb' }] : []),
                              ...(selectedSimActive && pt.simForecast != null ? [{ label: '模拟预测', value: `${fmtNum(pt.simForecast, 0)} ${unit}`, color: '#f59e0b' }] : []),
                              ...(pt.ciLower != null && pt.ciUpper != null
                                ? [{ label: '备货区间', value: `${fmtNum(pt.ciLower, 0)} ~ ${fmtNum(pt.ciUpper, 0)} ${unit}`, color: '#a78bfa' }]
                                : []),
                              { label: '较上期环比', value: momText, color: '#64748b' },
                            ]
                          : [
                              { label: '历史实际销量', value: `${fmtNum(pt.actual || 0, 0)} ${unit}`, color: '#475569', bold: true },
                              { label: '较上期环比', value: momText, color: '#64748b' },
                            ];
                        return (
                          <ChartTooltipCard
                            title={pt.rangeTitle}
                            badge={isFc ? '未来预测' : '历史实绩'}
                            badgeTone={isFc ? 'forecast' : 'history'}
                            rows={rows}
                            note={reasonNote}
                            noteTone={reasonNote ? 'warn' : 'neutral'}
                            footer={!isFc
                              ? granularity === 'month' ? '按自然月日历天数折算的实际出货量' : '该周 7 天实际出货合计'
                              : undefined}
                          />
                        );
                      }}
                    />
                    {lastHistory && firstForecast && (
                      <ReferenceLine
                        x={lastHistory.axisLabel}
                        stroke="#4f46e5"
                        strokeWidth={1.5}
                        strokeDasharray="4 4"
                        label={(props) => <PredictionStartPill viewBox={props.viewBox as ChartViewBox} />}
                      />
                    )}
                    {activeEventPoint && (
                      <ReferenceLine
                        x={activeEventPoint.axisLabel}
                        stroke="#f59e0b"
                        strokeWidth={1.3}
                        strokeDasharray="3 3"
                        label={{ value: '事件节点', position: 'insideTopRight', fill: '#b45309', fontSize: 10, fontWeight: 600 }}
                      />
                    )}
                    <Area isAnimationActive={false} type="monotone" dataKey="band" name="备货区间" fill="#ddd6fe" stroke="none" fillOpacity={0.5} />
                    <Area isAnimationActive={false} type="monotone" dataKey="actual" name="历史实绩" stroke="#1e293b" strokeWidth={2.2}
                      fill="url(#demandHistGrad)" dot={(props) => renderDemandDot(props, 'history')}
                      activeDot={{ r: 4.5, fill: '#1e293b', stroke: '#fff', strokeWidth: 1.5 }} />
                    <Line isAnimationActive={false} type="monotone" dataKey="baselineLine" name="算法基线" stroke="#2563eb" strokeWidth={1.6} strokeDasharray="5 4" dot={false} />
                    <Line isAnimationActive={false} type="monotone" dataKey="forecastLine" name="生效预测" stroke="#7c3aed" strokeWidth={2.4}
                      dot={(props) => renderDemandDot(props, 'forecast')} activeDot={{ r: 4.5, fill: '#6d28d9', stroke: '#fff', strokeWidth: 1.5 }} />
                    {selectedSimActive && (
                      <Line isAnimationActive={false} type="monotone" dataKey="simForecast" name="模拟预测" stroke="#f59e0b" strokeWidth={2} strokeDasharray="2 3" dot={false} />
                    )}
                  </ComposedChart>
                </ResponsiveContainer>
              </div>

              {eventBarItems.length > 0 && (
                <div className="demand-event-strip">
                  <div className="demand-event-strip-head">
                    <strong>关键事件归因</strong>
                    <span>悬停高亮图表节点 · 点击查看「为什么是这个数」</span>
                  </div>
                  <div className="demand-event-list">
                    {eventBarItems.map((item) => (
                      <button
                        key={`${item.event_id}-${item.pointKey}`}
                        type="button"
                        className={`demand-event-item ${hoverEventKey === item.pointKey ? 'is-active' : ''}`}
                        onMouseEnter={() => setHoverEventKey(item.pointKey)}
                        onMouseLeave={() => setHoverEventKey('')}
                        onFocus={() => setHoverEventKey(item.pointKey)}
                        onBlur={() => setHoverEventKey('')}
                        onClick={() => {
                          setHoverEventKey(item.pointKey);
                          if (selectedRow) setLedgerSku(selectedRow);
                        }}
                        title={`${item.dateLabel} · ${item.reason} · ${fmtSignedQty(item.delta, unit)}`}
                      >
                        <span className={`demand-event-dot ${item.status === '待审核' ? 'is-pending' : 'is-adopted'}`} />
                        <span className="demand-event-main">
                          <span className="demand-event-date tnum">{item.dateLabel}</span>
                          <span className="demand-event-type">{item.event_type}</span>
                          <strong className={item.delta >= 0 ? 'is-up' : 'is-down'}>{fmtSignedQty(item.delta, unit)}</strong>
                          <em>{item.timingLabel}</em>
                          {item.status === '待审核' && <i>待审</i>}
                        </span>
                        <span className="demand-event-reason">{item.reason}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* 底部条：正式态只读数字 / 模拟态可推演 */}
              <div style={{
                marginTop: 10, padding: '10px 12px', borderRadius: 9, ...betweenStyle,
                background: simActive ? '#fffbeb' : '#f8fafc', border: `1px solid ${simActive ? '#fde68a' : '#e2e8f0'}`,
              }}>
                {!simActive ? (
                  <>
                    <span style={{ fontSize: 12, color: '#475569' }}>
                      当前 12 周预测 <strong className="tnum">{fmtNum(selectedRow?.current_12w ?? 0, 0)}</strong> {unit} ·
                      算法基线 {fmtNum(selectedRow?.baseline_12w ?? 0, 0)} · 事件修正 {fmtSignedQty(selectedRow?.event_12w ?? 0)} ·
                      回测准确度 <strong>{selectedRow?.wape_with_events != null ? `${Math.round((100 - selectedRow.wape_with_events) * 10) / 10}%`
                        : selectedRow?.wape_baseline != null ? `${Math.round((100 - selectedRow.wape_baseline) * 10) / 10}%` : '—'}</strong>
                    </span>
                    <button className="btn btn-sm" onClick={openGlobalSim}>进模拟测算 →</button>
                  </>
                ) : (
                  <>
                    <span style={{ fontSize: 12, color: '#92400e' }}>
                      模拟态：全公司 12 周总量 {fmtNum(simOld, 0)} → <strong>{fmtNum(simNew, 0)}</strong>
                      {simDemand ? (selectedSimActive ? '（已影响当前 SKU）' : '（本轮单品调整不影响当前 SKU）') : '（当前模拟未改需求侧）'}
                    </span>
                    <div style={rowStyle}>
                      <div className="seg-group">
                        <button className={`seg-btn ${adjustMode === 'pct' ? 'active' : ''}`} onClick={() => setAdjustMode('pct')}>幅度 %</button>
                        <button className={`seg-btn ${adjustMode === 'qty' ? 'active' : ''}`} onClick={() => setAdjustMode('qty')}>目标量</button>
                      </div>
                      <input type="number" className="text-input tnum" style={{ width: 84, padding: '4px 8px' }} value={adjustValue} onChange={(e) => setAdjustValue(e.target.value)} />
                      <button className="btn btn-sm btn-primary" disabled={simRunning} onClick={() => void handleSkuSim()}>
                        {simRunning ? '推演中…' : '在模拟条中重算'}
                      </button>
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      ) : (
        /* 批量表格视图 */
        <div className="card">
          <div className="card-head" style={rowStyle}>
            <h3 className="card-title">
              批量预测表（{visibleSkus.length}）
              <span style={{ fontSize: 11, color: 'var(--muted)', marginLeft: 8, fontWeight: 500 }}>
                类 Excel 计划员工作台 · 正式态只读{simActive ? ' · 模拟态可改未来预测列' : ''}
              </span>
            </h3>
            <div style={rowStyle}>
              {simActive && batchDelta.changed > 0 && (
                <>
                  <span className="pill pill-warn">已手调 {batchDelta.changed} 个 SKU · {fmtSignedQty(batchDelta.delta)}</span>
                  <button className="btn btn-sm btn-soft" disabled={syncingBatch} onClick={() => void syncBatchEdits()}>
                    {syncingBatch ? '同步中…' : '同步手调到模拟条'}
                  </button>
                </>
              )}
              <input className="text-input demand-search" style={{ padding: '4px 8px' }} placeholder="搜名称 / 编码" value={search} onChange={(e) => setSearch(e.target.value)} />
            </div>
          </div>
          <div className="tbl-wrap" style={{ maxHeight: 620, overflowY: 'auto' }}>
            <table className="tbl">
              <thead>
                <tr>
                  <th>SKU 编码 / 名称</th><th>品类</th><th className="num">近 12 周实绩</th><th className="num">算法基线</th>
                  <th className="num">因子 + 事件修正</th><th className="num">未来 12 周预测</th><th className="num">环比 / 波动</th>
                  <th>状态</th><th>操作</th>
                </tr>
              </thead>
              <tbody>
                {visibleSkus.map((s) => {
                  const growth = s.hist_12w > 0 ? Math.round(((s.current_12w - s.hist_12w) / s.hist_12w) * 1000) / 10 : null;
                  const adj = s.factor_12w + s.event_12w;
                  return (
                    <tr key={s.sku_id} className={s.risk_level === '高' || (s.fva != null && s.fva < 0) ? 'demand-row-watch' : undefined}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{s.sku_name}</div>
                        <div className="tnum" style={{ fontSize: 10.5, color: 'var(--muted)' }}>{s.sku_id}</div>
                        <div className="demand-sku-badges">
                          <span className="demand-tag">ABC-XYZ · {s.demand_class || '未分级'}</span>
                          <span className="demand-tag is-model">{s.selected_model || '未选模'}</span>
                          {s.fva != null && s.fva < 0 && <span className="demand-tag is-negative">FVA {s.fva} pt</span>}
                        </div>
                      </td>
                      <td>{s.category}</td>
                      <td className="num tnum">{fmtNum(s.hist_12w, 0)}</td>
                      <td className="num tnum">{fmtNum(s.baseline_12w, 0)}</td>
                      <td className="num tnum" title={batchEventTitle(s)} style={{ color: adj !== 0 ? '#6d28d9' : 'var(--muted)', fontWeight: adj !== 0 ? 600 : 400 }}>
                        {adj === 0 ? '—' : fmtSignedQty(adj)}
                      </td>
                      <td className="num">
                        {simActive ? (
                          <input
                            type="number" className="text-input tnum" style={{ width: 92, padding: '3px 6px', textAlign: 'right' }}
                            value={simEdits[s.sku_id] ?? Math.round(s.current_12w)}
                            onChange={(e) => { const v = Number(e.target.value); setSimEdits((prev) => ({ ...prev, [s.sku_id]: v })); }}
                            onBlur={(e) => commitSimEdit(s.sku_id, Number(e.target.value))}
                            onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); }}
                          />
                        ) : (
                          <strong className="tnum">{fmtNum(s.current_12w, 0)} {s.unit}</strong>
                        )}
                      </td>
                      <td className="num tnum" style={{ color: (growth ?? 0) >= 0 ? '#047857' : '#b91c1c' }}>
                        {growth != null ? `${growth >= 0 ? '+' : ''}${growth}%` : '新品'}
                      </td>
                      <td><span className={riskPill(s.risk_level)} title={s.risk_reason}>{s.risk_level}</span></td>
                      <td><button className="btn btn-sm" onClick={() => setLedgerSku(s)}>白盒账单</button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <SlideDrawer
        open={Boolean(selectedRow) && skuDrawerOpen}
        onClose={() => setSkuDrawerOpen(false)}
        title={selectedRow ? `${selectedRow.sku_name} · 单品预测详情` : '单品预测详情'}
        subtitle={selectedRow ? `${selectedRow.sku_id} · ${selectedRow.category} · 主产线 ${selectedRow.main_line}` : ''}
        width={620}
      >
        {selectedRow && (() => {
          const model = detail?.model_selection?.selected_model || selectedRow.selected_model || '未选模';
          const wapeBase = detail?.model_selection?.wape_baseline ?? selectedRow.wape_baseline;
          const wapeEvents = detail?.model_selection?.wape_with_events ?? selectedRow.wape_with_events;
          const fva = detail?.model_selection?.fva ?? selectedRow.fva;
          return (
            <div className="demand-sku-detail">
              <div className="demand-algo-strip">
                <div><span>选模</span><strong>{model || '—'}</strong></div>
                <div><span>WAPE</span><strong>{wapeBase != null ? `${wapeBase}%` : '—'} → {wapeEvents != null ? `${wapeEvents}%` : '待实绩'}</strong></div>
                <div><span>FVA</span><strong className={fva != null && fva < 0 ? 'is-risk' : ''}>{fva != null ? `${fva >= 0 ? '+' : ''}${fva} pt` : '待核验'}</strong></div>
                <div className="is-wide"><span>风险归因</span><strong>{selectedRow.risk_reason || '暂无风险归因'}</strong></div>
              </div>
              {detail?.model_selection?.selection_reason && (
                <div className="demand-drawer-note">选模依据：{detail.model_selection.selection_reason}</div>
              )}

              <div className="demand-drawer-chart-head">
                <strong>销量走势与预测</strong>
                <span>{granularity === 'week' ? '按周 · 未来 12 周' : '按月 · 未来约 6 个月'} · 灰=实绩，蓝虚线=基线，紫=生效预测</span>
              </div>
              <div className="demand-drawer-chart">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={chartData} margin={{ top: 26, right: 12, left: 2, bottom: 4 }}>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                    {firstHistory && lastHistory && (
                      <ReferenceArea
                        x1={firstHistory.axisLabel}
                        x2={lastHistory.axisLabel}
                        fill="#f1f5f9"
                        fillOpacity={0.78}
                        ifOverflow="extendDomain"
                        label={{ value: '历史实绩', position: 'insideTopLeft', fill: '#64748b', fontSize: 10, fontWeight: 600, dx: 3, dy: 1 }}
                      />
                    )}
                    {lastHistory && lastForecast && (
                      <ReferenceArea
                        x1={lastHistory.axisLabel}
                        x2={lastForecast.axisLabel}
                        fill="#3b82f6"
                        fillOpacity={0.075}
                        ifOverflow="extendDomain"
                        label={{ value: '未来预测区间 →', position: 'insideTopLeft', fill: '#4f46e5', fontSize: 10, fontWeight: 600, dx: 3, dy: 1 }}
                      />
                    )}
                    {lastHistory && firstForecast && (
                      <ReferenceLine x={lastHistory.axisLabel} stroke="#4f46e5" strokeWidth={1.3} strokeDasharray="4 4" />
                    )}
                    <XAxis dataKey="axisLabel" interval="preserveStartEnd" minTickGap={18} tick={{ fontSize: 10, fill: '#64748b' }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} />
                    <YAxis tick={{ fontSize: 10, fill: '#64748b' }} tickFormatter={(v: number) => formatQtyAxis(v)} tickLine={false} axisLine={false} width={44} />
                    <Area isAnimationActive={false} type="monotone" dataKey="actual" name="历史实绩" stroke="#1e293b" strokeWidth={1.8} fill="#e2e8f0" fillOpacity={0.35} dot={false} />
                    <Line isAnimationActive={false} type="monotone" dataKey="baselineLine" name="算法基线" stroke="#2563eb" strokeWidth={1.4} strokeDasharray="5 4" dot={false} />
                    <Line isAnimationActive={false} type="monotone" dataKey="forecastLine" name="生效预测" stroke="#7c3aed" strokeWidth={2.1} dot={false} />
                    {selectedSimActive && (
                      <Line isAnimationActive={false} type="monotone" dataKey="simForecast" name="模拟预测" stroke="#f59e0b" strokeWidth={1.8} strokeDasharray="2 3" dot={false} />
                    )}
                  </ComposedChart>
                </ResponsiveContainer>
              </div>

              <div className="demand-drawer-facts">
                <span>近 12 周实绩 <strong>{fmtNum(selectedRow.hist_12w, 0)} {selectedRow.unit}</strong></span>
                <span>当前预测 <strong>{fmtNum(selectedRow.current_12w, 0)} {selectedRow.unit}</strong></span>
                <span>已采纳事件 <strong>{selectedRow.adopted_events} 条</strong></span>
                <span>待审事件 <strong>{selectedRow.pending_events} 条</strong></span>
              </div>

              <div className="demand-ledger-events">
                <div className="demand-ledger-events-head">
                  <strong>已采纳销售事件明细</strong>
                  <span>{ledgerEventsLoading ? '加载中…' : `${ledgerEvents.length} 条`}</span>
                </div>
                {ledgerEventsLoading ? (
                  <div className="demand-ledger-events-empty">正在核对该 SKU 的已采纳事件…</div>
                ) : ledgerEvents.length === 0 ? (
                  <div className="demand-ledger-events-empty">当前 SKU 暂无已采纳销售事件</div>
                ) : (
                  <div className="demand-ledger-events-list">
                    {ledgerEvents.map((event) => (
                      <div className="demand-ledger-event" key={event.event_id}>
                        <div className="demand-ledger-event-date tnum">
                          {event.start_week.slice(5).replace('-', '/')}
                          {event.end_week && event.end_week !== event.start_week ? ` ~ ${event.end_week.slice(5).replace('-', '/')}` : ''}
                        </div>
                        <div className="demand-ledger-event-copy">
                          <strong>{event.reason || event.event_type}</strong>
                          <span>{event.event_id} · 提报人 {event.owner || '—'} · 影响周 {event.start_week.slice(5)} 起</span>
                        </div>
                        <strong className={event.total_impact >= 0 ? 'is-up' : 'is-down'}>
                          {fmtSignedQty(event.total_impact, selectedRow.unit)}
                        </strong>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {simActive ? (
                <div className="demand-drawer-sim">
                  <div>
                    <strong>模拟态 · 单品手调</strong>
                    <span>只写入模拟草稿，未发布不影响生效预测</span>
                  </div>
                  <div className="demand-drawer-sim-controls">
                    <div className="seg-group">
                      <button className={`seg-btn ${adjustMode === 'pct' ? 'active' : ''}`} onClick={() => setAdjustMode('pct')}>幅度 %</button>
                      <button className={`seg-btn ${adjustMode === 'qty' ? 'active' : ''}`} onClick={() => setAdjustMode('qty')}>目标量</button>
                    </div>
                    <input type="number" className="text-input tnum" value={adjustValue} onChange={(e) => setAdjustValue(e.target.value)} />
                    <button className="btn btn-sm btn-primary" disabled={simRunning} onClick={() => void handleSkuSim()}>
                      {simRunning ? '推演中…' : '在模拟条中重算'}
                    </button>
                  </div>
                </div>
              ) : (
                <div className="demand-drawer-note">正式版只读：需要手调预测时，请先点击顶部「模拟调整预测」进入沙盒。</div>
              )}

              <div className="demand-drawer-actions">
                <button className="btn btn-sm" onClick={() => { setSkuDrawerOpen(false); setLedgerSku(selectedRow); }}>
                  展开算法白盒账单 →
                </button>
              </div>
            </div>
          );
        })()}
      </SlideDrawer>

      {/* 白盒抽屉：加减法构成账 */}
      {simActive && batchDelta.changed > 0 && (
        <div className="demand-sim-dock" role="status">
          <span>
            已手调 <strong>{batchDelta.changed}</strong> 个 SKU，合计变动{' '}
            <strong className={batchDelta.delta >= 0 ? 'is-up' : 'is-down'}>{fmtSignedQty(batchDelta.delta)}</strong>
          </span>
          <button className="btn btn-sm btn-primary" disabled={syncingBatch} onClick={() => void syncBatchEdits()}>
            {syncingBatch ? '同步中…' : '同步到模拟条'}
          </button>
        </div>
      )}

      <SlideDrawer
        open={eventsOpen}
        onClose={() => setEventsOpen(false)}
        title="销售事件审批"
        subtitle={eventLoading ? '正在加载销售事件…' : `待审 ${eventRows.filter((r) => r.status === '待审核').length} 条 · 已采纳 ${eventRows.filter((r) => r.status === '已采纳').length} 条 · 审批后需一键预测才写入版本`}
        width={560}
      >
        <div className="event-drawer">
          <div className="seg-group" style={{ marginBottom: 12 }}>
            <button className={`seg-btn ${eventTab === 'pending' ? 'active' : ''}`} onClick={() => setEventTab('pending')}>
              待审 {eventRows.filter((r) => r.status === '待审核').length}
            </button>
            <button className={`seg-btn ${eventTab === 'adopted' ? 'active' : ''}`} onClick={() => setEventTab('adopted')}>
              已采纳 {eventRows.filter((r) => r.status === '已采纳').length}
            </button>
            <button className="seg-btn" onClick={() => void refreshEvents()}>刷新</button>
          </div>

          {eventLoading ? (
            <div className="empty-state" style={{ padding: '24px 0' }}>正在加载销售事件…</div>
          ) : (() => {
            const rows = eventRows.filter((r) => (eventTab === 'pending' ? r.status === '待审核' : r.status === '已采纳'));
            if (!rows.length) {
              return <div className="empty-state" style={{ padding: '24px 0' }}>暂无{eventTab === 'pending' ? '待审批' : '已采纳'}销售事件</div>;
            }
            return (
              <div className="event-list">
                {rows.map((r) => (
                  <div className="event-card" key={r.event_id}>
                    <div className="event-card-head">
                      <span className="event-card-id">{r.event_id}</span>
                      <span className="pill pill-soft">{r.event_type}</span>
                      <span className={`pill ${r.status === '已采纳' ? 'pill-ok' : 'pill-warn'}`}>{r.status}</span>
                      <strong className="event-card-impact">{fmtSignedQty(r.total_impact)}</strong>
                    </div>
                    <div className="event-card-sku">{r.sku_id} · {overview.skus.find((s) => s.sku_id === r.sku_id)?.sku_name || '—'} · 来源 {r.source || '—'} · {r.owner || '—'}</div>
                    <div className="event-card-reason">{r.reason}</div>
                    {(r.weeks || []).length > 0 && (
                      <div className="event-week-list">
                        {(r.weeks || []).slice(0, 6).map((w) => (
                          <span className="event-week-chip" key={`${r.event_id}-${w.week_start}`}>
                            {w.week_start.slice(5)} <strong className={w.delta_qty >= 0 ? 'is-up' : 'is-down'}>{fmtSignedQty(w.delta_qty)}</strong>
                          </span>
                        ))}
                        {(r.weeks || []).length > 6 && <span className="event-week-more">+{(r.weeks || []).length - 6} 周</span>}
                      </div>
                    )}
                    {eventTab === 'pending' && (
                      <div className="event-card-actions">
                        <button className="btn btn-sm btn-primary" disabled={eventBusy === r.event_id} onClick={() => void handleEventDecision(r, 'adopt')}>
                          采纳
                        </button>
                        <button className="btn btn-sm" disabled={eventBusy === r.event_id} onClick={() => void handleEventDecision(r, 'reject')}>
                          驳回
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            );
          })()}

          <div className="event-form">
            <div className="event-form-title">手动新增促销 / 大客户事件</div>
            <div className="event-form-row">
              <label>
                SKU
                <select value={newEvent.sku_id} onChange={(e) => { setNewEvent((p) => ({ ...p, sku_id: e.target.value })); setEventDraft(null); }}>
                  {overview.skus.map((s) => <option key={s.sku_id} value={s.sku_id}>{s.sku_id} · {s.sku_name}</option>)}
                </select>
              </label>
              <label>
                事件类型
                <select value={newEvent.event_type} onChange={(e) => setNewEvent((p) => ({ ...p, event_type: e.target.value }))}>
                  {['促销', '上新', '大单/团购', '供应/缺货', '节后回落', '停产'].map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
              </label>
              <label>
                影响周数
                <input type="number" min={1} max={12} value={newEvent.weeks} onChange={(e) => setNewEvent((p) => ({ ...p, weeks: Math.max(1, Math.min(12, Number(e.target.value) || 1)) }))} />
              </label>
            </div>
            <textarea
              className="event-form-reason"
              placeholder="填写业务原因（如：双十二大促，乳酸菌饮品加推 2 万箱，持续 3 周）——无原因事件会被规则拦截"
              value={newEvent.reason}
              onChange={(e) => setNewEvent((p) => ({ ...p, reason: e.target.value }))}
              rows={3}
            />
            <div className="event-form-actions">
              <button className="btn btn-sm" disabled={eventBusy === 'draft'} onClick={() => void handleDraftEvent()}>
                {eventBusy === 'draft' ? '测算中…' : '生成影响草稿'}
              </button>
              {eventDraft && (
                <>
                  <span className="sub-text">合计 {fmtSignedQty(eventDraft.total)} · {eventDraft.weeks.length} 周</span>
                  <button className="btn btn-sm btn-primary" disabled={eventBusy === 'submit'} onClick={() => void handleSubmitEvent(false)}>提交待审</button>
                  <button className="btn btn-sm" disabled={eventBusy === 'submit'} onClick={() => void handleSubmitEvent(true)}>直接采纳</button>
                </>
              )}
            </div>
            {eventDraft && (
              <div className="event-draft-weeks">
                {eventDraft.weeks.map((w) => (
                  <span className="event-week-chip" key={w.week_start}>
                    {w.week_start.slice(5)} <strong className={w.delta_qty >= 0 ? 'is-up' : 'is-down'}>{fmtSignedQty(w.delta_qty)}</strong>
                  </span>
                ))}
              </div>
            )}
          </div>
        </div>
      </SlideDrawer>

      <SlideDrawer
        open={Boolean(ledgerSku)}
        onClose={() => setLedgerSku(null)}
        title={ledgerSku ? `${ledgerSku.sku_name} · 这个数怎么来的` : '白盒账单'}
        subtitle={ledgerSku ? `${ledgerSku.sku_id} · ${ledgerSku.category} · 未来 12 周` : ''}
        width={480}
      >
        {ledgerSku && (() => {
          const ledgerRatio = ratioForSku(ledgerSku.sku_id);
          const simDelta = simDemand && ledgerRatio !== 1 ? Math.round(ledgerSku.current_12w * (ledgerRatio - 1) * 10) / 10 : 0;
          const lines = [
            { label: '历史统计基线', value: ledgerSku.baseline_12w, note: '近 12 周实绩外推' },
            { label: '季节与因子贡献', value: ledgerSku.factor_12w, note: '节假日 / 促销日历 / 渠道权重' },
            { label: '已采纳销售事件', value: ledgerSku.event_12w, note: '已审批的大单 / 促销事件' },
            ...(simDemand && ledgerRatio !== 1 ? [{ label: '本轮模拟调整', value: simDelta, note: '模拟条推演，未发布不落库' }] : []),
          ];
          const total = ledgerSku.current_12w + simDelta;
          const gap = ledgerSku.current_12w - (ledgerSku.baseline_12w + ledgerSku.factor_12w + ledgerSku.event_12w);
          return (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div style={noteStyle}>
                这是当前生效版本的销量预测对账单：从历史统计基线出发，逐层叠加因子与已采纳事件，落到最终 12 周合计。
              </div>

              <div style={{ border: '1px solid #e2e8f0', borderRadius: 10, overflow: 'hidden' }}>
                {lines.map((r) => (
                  <div key={r.label} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '10px 12px', borderBottom: '1px dashed #e2e8f0', background: '#fff' }}>
                    <div>
                      <div style={{ fontSize: 12.5, fontWeight: 600, color: '#0f172a' }}>{r.label}</div>
                      <div style={{ fontSize: 11, color: 'var(--muted)' }}>{r.note}</div>
                    </div>
                    <div className="tnum" style={{ fontSize: 14, fontWeight: 700, color: r.value >= 0 ? '#0f172a' : '#b91c1c' }}>
                      {r.value >= 0 ? '+' : ''}{fmtNum(r.value, 1)}
                    </div>
                  </div>
                ))}
                <div style={{ ...betweenStyle, padding: 12, background: '#f5f3ff' }}>
                  <div style={{ fontSize: 13, fontWeight: 700, color: '#4c1d95' }}>＝ 当前 12 周预测</div>
                  <div className="tnum" style={{ fontSize: 18, fontWeight: 800, color: '#5b21b6' }}>{fmtNum(total, 0)} {ledgerSku.unit}</div>
                </div>
              </div>

              <div className="demand-ledger-events">
                <div className="demand-ledger-events-head">
                  <strong>已采纳销售事件明细</strong>
                  <span>{ledgerEventsLoading ? '加载中…' : `${ledgerEvents.length} 条`}</span>
                </div>
                {ledgerEventsLoading ? (
                  <div className="demand-ledger-events-empty">正在核对该 SKU 的已采纳事件…</div>
                ) : ledgerEvents.length === 0 ? (
                  <div className="demand-ledger-events-empty">当前 SKU 暂无已采纳销售事件</div>
                ) : (
                  <div className="demand-ledger-events-list">
                    {ledgerEvents.map((event) => (
                      <div className="demand-ledger-event" key={event.event_id}>
                        <div className="demand-ledger-event-date tnum">
                          {event.start_week.slice(5).replace('-', '/')}
                          {event.end_week && event.end_week !== event.start_week ? ` ~ ${event.end_week.slice(5).replace('-', '/')}` : ''}
                        </div>
                        <div className="demand-ledger-event-copy">
                          <strong>{event.reason || event.event_type}</strong>
                          <span>{event.event_id} · 提报人 {event.owner || '—'} · 影响周 {event.start_week.slice(5)} 起</span>
                        </div>
                        <strong className={event.total_impact >= 0 ? 'is-up' : 'is-down'}>
                          {fmtSignedQty(event.total_impact, ledgerSku.unit)}
                        </strong>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {Math.abs(gap) >= 0.2 && (
                <div style={{ fontSize: 11, color: '#92400e' }}>* 对账尾差 {gap >= 0 ? '+' : ''}{gap.toFixed(1)} 件，来自逐周四舍五入。</div>
              )}

              <div style={{ padding: 12, borderRadius: 10, background: '#f0f9ff', border: '1px solid #bae6fd' }}>
                <div style={{ fontSize: 12.5, fontWeight: 700, color: '#075985', marginBottom: 6 }}>历史信用背书</div>
                <div style={{ fontSize: 12, color: '#0c4a6e', lineHeight: 1.7 }}>
                  算法基线回测 WAPE <strong>{ledgerSku.wape_baseline ?? '—'}%</strong>
                  {ledgerSku.wape_with_events != null && (
                    <>，叠加事件后 <strong>{ledgerSku.wape_with_events}%</strong>（准确度 <strong>{Math.round((100 - ledgerSku.wape_with_events) * 10) / 10}%</strong>）</>
                  )}
                  ，人工修正增益 FVA <strong>{ledgerSku.fva != null ? `${ledgerSku.fva >= 0 ? '+' : ''}${ledgerSku.fva} pt` : '待实绩核验'}</strong>。
                </div>
              </div>

              <div style={{ padding: 12, borderRadius: 10, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 12, fontWeight: 700, color: '#334155', marginBottom: 4 }}>边界说明</div>
                <div style={{ fontSize: 11.5, color: '#64748b', lineHeight: 1.7 }}>
                  工厂停机、设备检修或原料缺料属于供应侧问题，不会修改市场需求预测；它们只在排产与库存页体现为交付风险。
                </div>
              </div>

              <div style={{ fontSize: 10.5, color: 'var(--muted)' }}>
                数据版本 {overview.version} · 优选模型 {ledgerSku.selected_model} · 单品行风险：{ledgerSku.risk_reason}
              </div>
            </div>
          );
        })()}
      </SlideDrawer>
    </div>
  );
}
