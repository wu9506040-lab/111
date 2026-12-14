import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceArea,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiGet, fmtNum } from '../api/client';
import {
  BalancedChartPoint,
  buildBalancedTimeSeries,
  ChartTooltipCard,
  ChartViewBox,
  formatQtyAxis,
  PredictionStartPill,
  TimeGranularity,
  TooltipRow,
} from '../components/ChartUtils';
import {
  EventPointItem,
  SalesEvent,
  buildEventAttribution,
  compactEventSummary,
  factorReason,
} from '../components/eventAttribution';
import { InfoTip } from '../components/InfoTip';
import { useAppContext } from '../store/AppContext';

interface DemandKpiLite {
  version: string;
  kpis: {
    pending_events: number;
  };
}

interface CockpitData {
  version: string;
  aps_version: string;
  mode: string;
  factory: string;
  kpis: {    forecast_12w_total: number;
    forecast_12w_weeks: number;
    backtest_accuracy_pct: number;
    backtest_wape_pct: number;
    fva_pt: number;
    plan_achieve_pct: number;
    aps_otd_pct: number;
    aps_load_pct: number;
    week_load_pct: number;
    forecast_load_pct: number;
    forecast_load_peak_pct: number;
    forecast_load_peak_week: string;
    forecast_load_peak_is_holiday?: boolean;
    forecast_load_holiday_peak_pct?: number;
    forecast_load_holiday_peak_week?: string;
    forecast_load_holiday_label?: string;
    aps_total_jobs?: number;
    aps_on_time_jobs?: number;
    aps_scheduled_hours: number;
    aps_available_hours: number;
    aps_version: string;
    aps_late_jobs: number;
    inventory_coverage_days: number;
    low_inventory_skus: number;
    shortage_materials: number;
    shortage_work_orders: number;
  };
  trend: {
    week: string;
    label: string;
    phase: string;
    actual: number | null;
    baseline: number | null;
    forecast: number | null;
    capacity: number | null;
  }[];
  category_mix: { category: string; qty: number; share_pct: number }[];
  line_loads: {
    line_code: string;
    line_name: string;
    factory_code: string;
    load_pct: number;
    scheduled_hours: number;
    available_hours: number;
    shortage_count: number;
  }[];
  factory_loads: {
    factory_code: string;
    factory_name: string;
    scheduled_hours: number;
    available_hours: number;
    load_pct: number;
  }[];
  risks: { title: string; detail: string; level: string; route: string }[];
  today_actions: { title: string; action_label: string; route: string }[];
}

type CockpitRoute = '/' | '/demand' | '/sop' | '/aps';

interface CockpitChartPoint extends BalancedChartPoint {
  confidenceRange: [number, number] | null;
  overCapRange: [number, number] | null;
  eventItems: EventPointItem[];
}

interface CockpitDotProps {
  cx?: number;
  cy?: number;
  payload?: CockpitChartPoint;
}

const CHART_HORIZONS = [
  { label: '展望 12 周', weeks: 12 },
  { label: '展望 27 周', weeks: 27 },
];

function loadColor(pct: number): string {
  if (pct > 90) return 'var(--risk, #dc2626)';
  if (pct >= 75) return 'var(--warn, #d97706)';
  return 'var(--ok, #059669)';
}

function toCockpitRoute(route: string): CockpitRoute {
  if (route === '/demand' || route === '/sop' || route === '/aps') return route;
  return '/';
}

function riskPillClass(level: string): string {
  if (level === '高') return 'pill-risk';
  if (level === '中') return 'pill-warn';
  return 'pill-ok';
}

function compactRiskTitle(title: string): string {
  const firstClause = title.split(/[，（）(]/)[0].trim();
  return firstClause || title;
}

interface ChartLabelBox {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

function OverCapBadge({ viewBox, text }: { viewBox?: ChartLabelBox; text: string }) {
  const centerX = (viewBox?.x ?? 0) + (viewBox?.width ?? 0) / 2;
  const centerY = viewBox?.y ?? 0;
  const badgeWidth = Math.max(82, text.length * 7 + 18);
  return (
    <g transform={`translate(${centerX}, ${centerY})`} pointerEvents="none">
      <rect
        x={-badgeWidth / 2}
        y={-34}
        width={badgeWidth}
        height={19}
        rx={9.5}
        fill="#be123c"
        stroke="#ffffff"
        strokeWidth={1.5}
      />
      <text x={0} y={-20.5} textAnchor="middle" fill="#ffffff" fontSize={10} fontWeight={700}>
        {text}
      </text>
    </g>
  );
}

function EndLineLabel({ viewBox, text, color }: { viewBox?: ChartLabelBox; text: string; color: string }) {
  const x = (viewBox?.x ?? 0) + (viewBox?.width ?? 0) + 8;
  const y = viewBox?.y ?? 0;
  return (
    <g pointerEvents="none">
      <text x={x} y={y + 4} fill={color} fontSize={11} fontWeight={700}>
        {text}
      </text>
    </g>
  );
}

function compactGap(gap: number | null): string {
  if (gap == null) return '—';
  const abs = Math.abs(gap);
  if (abs >= 10000) return `${(abs / 10000).toFixed(1)}万`;
  return `${fmtNum(abs, 0)} 件`;
}

function compactReason(
  point: CockpitChartPoint,
  overPct: number | null,
  granularity: TimeGranularity,
): { text: string; tone: 'risk' | 'warn' } | null {
  const isHoliday = point.explainNote.includes('节假日') || point.explainNote.includes('春节');
  const eventText = compactEventSummary(point.eventItems, '件', 2);
  const factorText = eventText ? null : factorReason(point, granularity, '件');
  if (!point.isOverCap && !isHoliday && !eventText && !factorText) return null;
  if (isHoliday) return { text: '含春节放假，有效产能大幅回落', tone: 'warn' };
  if (eventText) return { text: eventText, tone: 'warn' };
  if (factorText) return { text: factorText, tone: 'warn' };
  return { text: `需求超有效产能 ${overPct ?? '—'}%`, tone: 'risk' };
}

export default function CockpitPage() {
  const { version, factory, mode, refreshTick, meta, simState, openGlobalSim, askAiWith } = useAppContext();
  const navigate = useNavigate();
  const [data, setData] = useState<CockpitData | null>(null);
  const [pendingEvents, setPendingEvents] = useState(0);
  const [eventRows, setEventRows] = useState<SalesEvent[]>([]);
  const [chartGranularity, setChartGranularity] = useState<TimeGranularity>('month');
  const [chartHorizon, setChartHorizon] = useState<number>(27);
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    setError('');
    apiGet<CockpitData>('/cockpit/overview', {
      version: version || undefined,
      factory,
      mode,
      horizon_weeks: chartHorizon,
    })
      .then((res) => {
        if (alive) setData(res);
      })
      .catch((e) => {
        if (alive) setError((e as Error).message);
      });
    apiGet<DemandKpiLite>('/demand/overview', { version: version || undefined, factory, mode: 'adj' })
      .then((res) => { if (alive) setPendingEvents(Number(res.kpis.pending_events || 0)); })
      .catch(() => { /* 总览不因需求附属摘要失败而中断 */ });
    return () => {
      alive = false;
    };
  }, [version, factory, mode, chartHorizon, refreshTick]);

  useEffect(() => {
    let alive = true;
    apiGet<SalesEvent[]>('/demand/events', { status: '已采纳' })
      .then((rows) => { if (alive) setEventRows(rows); })
      .catch(() => { if (alive) setEventRows([]); });
    return () => { alive = false; };
  }, [refreshTick, version, factory]);

  const chartPoints = useMemo<BalancedChartPoint[]>(() => {
    const raw = (data?.trend || []).map((t) => ({
      week: t.week,
      phase: (t.phase === 'forecast' ? 'forecast' : 'history') as 'history' | 'forecast',
      actual: t.actual,
      baseline: t.baseline,
      forecast: t.forecast,
      capacity: t.capacity,
    }));
    return buildBalancedTimeSeries(raw, chartGranularity, chartHorizon, 6);
  }, [data, chartGranularity, chartHorizon]);

  const eventAttribution = useMemo(
    () => buildEventAttribution(eventRows, chartPoints, chartGranularity),
    [eventRows, chartPoints, chartGranularity],
  );

  const chartData = useMemo<CockpitChartPoint[]>(() => {
    const rawWape = data?.kpis.backtest_wape_pct;
    const spread = Math.min(0.25, Math.max(0.01, Number.isFinite(rawWape) ? Number(rawWape) / 100 : 0.12));
    const historyKeys = chartPoints.filter((p) => p.phase === 'history').map((p) => p.key);
    const boundaryKey = historyKeys[historyKeys.length - 1];
    const firstForecastCapacity = chartPoints.find((p) => p.phase === 'forecast' && p.capacity != null)?.capacity ?? null;
    return chartPoints.map((point) => {
      const forecast = point.forecast;
      const isBoundary = boundaryKey != null && point.key === boundaryKey && point.actual != null;
      const capacity = isBoundary && point.capacity == null ? firstForecastCapacity : point.capacity;
      const confidenceRange =
        point.phase === 'forecast' && forecast != null && Number.isFinite(forecast)
          ? ([
              Math.max(0, Math.round(forecast * (1 - spread))),
              Math.round(forecast * (1 + spread)),
            ] as [number, number])
          : null;
      const overCapRange =
        point.isOverCap && point.capacity != null && forecast != null && forecast > point.capacity
          ? ([Math.round(point.capacity), Math.round(forecast)] as [number, number])
          : null;
      return {
        ...point,
        capacity,
        confidenceRange,
        overCapRange,
        eventItems: eventAttribution.get(point.key)?.items ?? [],
      };
    });
  }, [chartPoints, eventAttribution, data?.kpis.backtest_wape_pct]);

  const historyPoints = chartPoints.filter((p) => p.phase === 'history');
  const forecastPoints = chartPoints.filter((p) => p.phase === 'forecast');
  const firstHistory = historyPoints[0];
  const lastHistory = historyPoints[historyPoints.length - 1];
  const firstForecast = forecastPoints[0];
  const lastForecast = forecastPoints[forecastPoints.length - 1];
  const hasOverCap = forecastPoints.some((p) => p.isOverCap);
  const hasBusinessEvents = chartData.some((point) => point.eventItems.some((item) => item.status === '已采纳'));
  const horizonLabel = chartHorizon === 27 ? '27 周（约 6 个月）' : `${chartHorizon} 周`;
  const denseMonthAxis = chartGranularity === 'month' && chartData.length <= 15;

  const overCapPoints = forecastPoints.filter((p) => p.isOverCap && p.gap != null);
  const regularOverCapPoints = overCapPoints.filter(
    (p) => !p.explainNote.includes('节假日') && !p.explainNote.includes('春节'),
  );
  const worstOverCap = (regularOverCapPoints.length ? regularOverCapPoints : overCapPoints).reduce<BalancedChartPoint | null>(
    (worst, point) => {
      if (point.gap == null) return worst;
      if (!worst) return point;
      return point.gap < (worst.gap ?? 0) ? point : worst;
    },
    null,
  );

  if (error) return <div className="banner banner-err">加载经营总览失败：{error}</div>;
  if (!data) return <div className="banner banner-info">正在汇总公司经营大盘数据...</div>;

  const { kpis } = data;
  const sim = simState.active ? simState.result : null;
  const simOn = (key: 'demand' | 'inventory' | 'aps') => Boolean(simState.active && sim && simState.affected[key]);
  const isInsertEstimate = sim?.event_type === 'insert';

  const forecastValue = simOn('demand') && sim ? sim.diff.new_forecast_sum : kpis.forecast_12w_total;
  const forecastBefore = simOn('demand') && sim ? sim.diff.old_forecast_sum : null;
  const otdValue = simOn('aps') && sim ? sim.diff.new_otd : kpis.aps_otd_pct;
  const otdBefore = simOn('aps') && sim ? sim.diff.old_otd : null;
  const lateValue = simOn('aps') && sim ? sim.diff.new_late_count : kpis.aps_late_jobs;
  const lateBefore = simOn('aps') && sim ? sim.diff.old_late_count : null;

  const factoryLabel =
    factory === 'all' ? '全部工厂' : meta?.factories.find((f) => f.factory_code === factory)?.factory_name || factory;
  const decisionItems = data.risks.slice(0, 3);
  const firstRisk = decisionItems[0];

  const decisionAction = (route: string, idx: number) => {
    if (route === '/sop') return { label: '查缺料与在途 →', onClick: () => navigate('/sop?tab=material&onlyRisk=1') };
    if (route === '/aps') return { label: '看异常工单 →', onClick: () => navigate('/aps?onlyAbnormal=1') };
    if (route === '/demand') return { label: '去确认需求 →', onClick: () => navigate('/demand?openEvents=1') };
    if (idx === 0) return { label: '进模拟测算 →', onClick: openGlobalSim };
    return { label: '去确认异常 →', onClick: () => navigate(toCockpitRoute(route)) };
  };

  const boundaryKey = lastHistory?.key;
  const renderBoundaryDot = (props: CockpitDotProps) => {
    const point = props.payload;
    if (!boundaryKey || point?.key !== boundaryKey || props.cx == null || props.cy == null) return <g />;
    return <circle cx={props.cx} cy={props.cy} r={4.2} fill="#ffffff" stroke="#334155" strokeWidth={2} />;
  };
  const renderBusinessDot = (props: CockpitDotProps, phase: 'history' | 'forecast') => {
    const point = props.payload;
    if (!point || props.cx == null || props.cy == null) return <g />;
    const hasAdopted = point.eventItems.some((item) => item.status === '已采纳' && Math.abs(item.delta) >= 0.5);
    if (!hasAdopted) return <g />;
    return (
      <g>
        <circle
          cx={props.cx}
          cy={props.cy}
          r={5}
          fill="#f59e0b"
          stroke="#ffffff"
          strokeWidth={2}
          data-event-dot={phase}
        />
      </g>
    );
  };
  const renderForecastDot = (props: CockpitDotProps) => {
    const point = props.payload;
    if (point?.eventItems.some((item) => item.status === '已采纳' && Math.abs(item.delta) >= 0.5)) {
      return renderBusinessDot(props, 'forecast');
    }
    return renderBoundaryDot(props);
  };

  const holidayPoint = forecastPoints.find(
    (point) => point.explainNote.includes('春节') || point.explainNote.includes('节假日'),
  );
  const holidayLabel = holidayPoint?.explainNote.includes('春节') ? '春节' : '节假日';
  const worstGapBadge =
    worstOverCap?.gap != null
      ? `缺口 -${compactGap(worstOverCap.gap)} · ${Math.round(worstOverCap.loadPct ?? 0)}%`
      : '';
  const diagnosisConclusion = firstRisk?.title || `预测期平均负荷 ${kpis.forecast_load_pct}%，暂无重大缺口`;

  return (
    <div className="cockpit-page">
      <div className="page-head">
        <div>
          <h1 className="cockpit-page-title">
            公司经营与产销总览
            <InfoTip
              title="经营总览驾驶舱"
              text={`${meta?.enterprise.enterprise_name || '全公司'}全局经营大盘：12 周需求盘子、本周执行与预测负荷、交付与齐套风险，数字与排产页、模拟经营条同口径。`}
            />
          </h1>
        </div>
      </div>

      <nav className="cockpit-flowline" aria-label="需求预测到智能排产的产销主线">
        <button type="button" className="cockpit-flow-step" onClick={() => navigate('/demand?openEvents=1')}>
          <span className="cockpit-flow-index">①</span>
          <span className="cockpit-flow-copy">
            <strong>需求预测</strong>
            <small>{data.version || '当前版本'} · 待审事件 {pendingEvents}</small>
          </span>
        </button>
        <span className="cockpit-flow-arrow">→</span>
        <button type="button" className="cockpit-flow-step" onClick={() => navigate('/sop?tab=product&onlyRisk=1')}>
          <span className="cockpit-flow-index">②</span>
          <span className="cockpit-flow-copy">
            <strong>库存与齐套</strong>
            <small>低水位 {kpis.low_inventory_skus} · 缺料 {kpis.shortage_materials}</small>
          </span>
        </button>
        <span className="cockpit-flow-arrow">→</span>
        <button type="button" className="cockpit-flow-step" onClick={() => navigate('/aps?onlyAbnormal=1')}>
          <span className="cockpit-flow-index">③</span>
          <span className="cockpit-flow-copy">
            <strong>智能排产</strong>
            <small>当前方案 · OTD {fmtNum(otdValue, 1)}%</small>
          </span>
        </button>
      </nav>

      <div className="card cockpit-version-bar">
        <div className="cockpit-version-row">
          <span className="pill pill-brand">版本同步</span>
          <span>
            需求预测：<strong>{data.version || '—'}</strong>
          </span>
          <span className="cockpit-version-sep" />
          <span>
            正式排产：<strong>{kpis.aps_version || data.aps_version || '—'}</strong>
          </span>
          <span className="cockpit-version-sep" />
          <span className="cockpit-version-muted">库存与齐套：实时水位同步</span>
          <span className="cockpit-version-sep" />
          <span className="cockpit-version-muted">
            视角：<strong>{factoryLabel}</strong>
          </span>
          {simState.active && <span className="pill pill-warn cockpit-version-sim">模拟中 · 改动未发布</span>}
        </div>
      </div>

      <section className="cockpit-kpi-strip" aria-label="经营级 KPI">
        <div
          className={`cockpit-kpi-cell is-clickable ${simOn('demand') ? 'is-simulated' : ''}`}
          onClick={() => navigate('/demand')}
          onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); navigate('/demand'); } }}
          role="link"
          tabIndex={0}
          title="点击查看需求预测与事件审批"
        >
          {simOn('demand') && <span className="pill pill-warn cockpit-kpi-sim">模拟</span>}
          <div className="cockpit-kpi-label">
            <span className="cockpit-kpi-label-text">
              未来 12 周预测总量
              <InfoTip text="直接汇总当前生效预测版本未来 12 周的周度预测值，与智能排产页、模拟经营条使用同一个数字口径。" />
            </span>
          </div>
          <div className="cockpit-kpi-value tnum">{fmtNum(forecastValue, 0)}</div>
          <div className="cockpit-kpi-meta">
            回测准确度 {kpis.backtest_accuracy_pct}% · 与排产/模拟同口径
            {simOn('demand') && forecastBefore != null && (
              <span className="cockpit-kpi-delta">（原 {fmtNum(forecastBefore, 0)}）</span>
            )}
          </div>
        </div>

        <div
          className="cockpit-kpi-cell is-clickable"
          onClick={() => navigate('/aps')}
          onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); navigate('/aps'); } }}
          role="link"
          tabIndex={0}
          title="点击查看本周执行负荷与排产明细"
        >
          <div className="cockpit-kpi-label">
            <span className="cockpit-kpi-label-text">
              本周执行负荷 / 预测负荷
              <InfoTip text="本周执行负荷＝当前生效排程已排工时÷可用工时；预测负荷＝未来 12 周预测需求÷同期有效产能。" />
            </span>
          </div>
          <div className={`cockpit-kpi-value tnum ${kpis.week_load_pct > 95 ? 'is-risk' : ''}`}>{kpis.week_load_pct}%</div>
          <div className="cockpit-kpi-meta">
            预测期平均 {kpis.forecast_load_pct}% · 常规周峰值 {kpis.forecast_load_peak_pct}%
            {kpis.forecast_load_peak_is_holiday && kpis.forecast_load_holiday_peak_week
              ? `（${kpis.forecast_load_holiday_peak_week} ${kpis.forecast_load_holiday_label || '节假日周'}除外）`
              : kpis.forecast_load_peak_week
                ? `（${kpis.forecast_load_peak_week} 当周）`
                : ''}
          </div>
        </div>

        <div
          className={`cockpit-kpi-cell is-clickable ${simOn('aps') ? 'is-simulated' : ''}`}
          onClick={() => navigate('/aps?onlyAbnormal=1')}
          onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); navigate('/aps?onlyAbnormal=1'); } }}
          role="link"
          tabIndex={0}
          title="点击查看异常工单与排产影响"
        >
          {simOn('aps') && <span className="pill pill-warn cockpit-kpi-sim">模拟</span>}
          <div className="cockpit-kpi-label">
            <span className="cockpit-kpi-label-text">
              本周预计准时交付率
              <InfoTip text="按当前生效排程的预计完工时间与承诺交期核对得出；模拟态下为推演值，插单场景为估算值，发布重排后以生效排程为准。" />
            </span>
          </div>
          <div className={`cockpit-kpi-value tnum ${otdValue >= 85 ? 'is-ok' : 'is-warn'}`}>
            {otdValue}%
            {simOn('aps') && otdBefore != null && <span className="cockpit-kpi-inline-delta">原 {otdBefore}%</span>}
          </div>
          <div className="cockpit-kpi-meta">
            准时 {kpis.aps_on_time_jobs ?? '—'}/{kpis.aps_total_jobs ?? '—'} 单 · 排产延期 {lateValue} 单
            {simOn('aps') && lateBefore != null && <span>（原 {lateBefore} 单）</span>}
            {isInsertEstimate && simOn('aps') && <span className="cockpit-kpi-delta"> · 插单估算</span>}
            <span> · 缺料未排 {kpis.shortage_work_orders} 单（计入未按期）</span>
          </div>
        </div>

        <div
          className={`cockpit-kpi-cell is-clickable ${simOn('inventory') ? 'is-simulated' : ''}`}
          onClick={() => navigate('/sop?tab=product&onlyRisk=1')}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault();
              navigate('/sop?tab=product&onlyRisk=1');
            }
          }}
          role="link"
          tabIndex={0}
          title="点击查看库存与齐套明细"
        >
          {simOn('inventory') && <span className="pill pill-warn cockpit-kpi-sim">模拟</span>}
          <div className="cockpit-kpi-label">
            <span className="cockpit-kpi-label-text">
              库存与齐套预警
              <InfoTip text="成品按现有库存除以未来周均预测销量折算可售天数；原料按工单需求与在库/在途差额识别缺料风险。" />
            </span>
          </div>
          <div className={`cockpit-kpi-value tnum ${kpis.low_inventory_skus > 0 ? 'is-risk' : 'is-ok'}`}>
            {kpis.low_inventory_skus} 款
          </div>
          <div className="cockpit-kpi-meta">
            成品低水位 / 缺货 · {kpis.shortage_materials} 种原料缺料风险
          </div>
          <div className="cockpit-kpi-meta cockpit-kpi-meta-link">平均覆盖 {kpis.inventory_coverage_days} 天 · 点击看齐套建议 →</div>
        </div>
      </section>

      <div className="cockpit-decision-grid">
        <section className="card cockpit-chart-card">
          <div className="card-head cockpit-chart-head">
            <div>
              <h3 className="card-title cockpit-chart-title">
                供需平衡与产能预测
                <InfoTip
                  title="图表口径"
                  text="灰线为历史实绩，靛紫线为滚动预测需求，青绿虚线为同期有效产能上限；淡紫极淡带为按回测 WAPE 估算的 P10–P90 区间，珊瑚红包络为预测高于产能的风险区域。按月使用自然月日历天口径，切换跨度只影响图表，不影响上方 12 周主 KPI。"
                />
              </h3>
              <p className="cockpit-chart-subtitle">实绩 / 滚动预测 / 产能上限 · 超产风险一眼可见</p>
            </div>
            <div className="cockpit-chart-controls">
              <div className="seg-group">
                {([
                  ['month', '按月'],
                  ['week', '按周'],
                ] as [TimeGranularity, string][]).map(([g, label]) => (
                  <button key={g} className={`seg-btn ${chartGranularity === g ? 'active' : ''}`} onClick={() => setChartGranularity(g)}>
                    {label}
                  </button>
                ))}
              </div>
              <div className="seg-group">
                {CHART_HORIZONS.map((opt) => (
                  <button
                    key={opt.weeks}
                    className={`seg-btn ${chartHorizon === opt.weeks ? 'active' : ''}`}
                    onClick={() => setChartHorizon(opt.weeks)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="cockpit-chart-legend" aria-label="图例">
            <span className="cockpit-legend-item"><i className="cockpit-legend-line is-actual" />历史实绩</span>
            <span className="cockpit-legend-item"><i className="cockpit-legend-line is-forecast" />预测需求</span>
            <span className="cockpit-legend-item"><i className="cockpit-legend-line is-capacity" />有效产能</span>
            <span className="cockpit-legend-item"><i className="cockpit-legend-band is-confidence" />P10–P90 区间</span>
            {hasBusinessEvents && <span className="cockpit-legend-item"><i className="cockpit-legend-dot" />含业务事件</span>}
            {hasOverCap && <span className="cockpit-legend-item"><i className="cockpit-legend-band is-risk" />超产能风险</span>}
          </div>

          <div className="cockpit-chart-canvas">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartData} margin={{ top: 34, right: 68, left: 6, bottom: 4 }}>
                <defs>
                  <linearGradient id="cockpitActualFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#334155" stopOpacity={0.12} />
                    <stop offset="100%" stopColor="#334155" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="cockpitOverCapFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#f43f5e" stopOpacity={0.34} />
                    <stop offset="100%" stopColor="#f43f5e" stopOpacity={0.1} />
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
                <XAxis
                  dataKey="axisLabel"
                  interval={denseMonthAxis ? 0 : 'preserveStartEnd'}
                  minTickGap={denseMonthAxis ? 0 : 22}
                  tick={{ fontSize: 11, fill: '#64748b' }}
                  tickLine={false}
                  axisLine={{ stroke: '#cbd5e1' }}
                  tickMargin={9}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: '#64748b' }}
                  tickFormatter={(v: number) => formatQtyAxis(v)}
                  tickLine={false}
                  axisLine={false}
                  width={54}
                />
                <Tooltip
                  cursor={{ stroke: '#4f46e5', strokeWidth: 1.2, strokeDasharray: '3 3' }}
                  content={({ active, payload }) => {
                    if (!active || !payload || !payload.length) return null;
                    const pt = payload[0]?.payload as CockpitChartPoint | undefined;
                    if (!pt) return null;
                    const isFc = pt.phase === 'forecast';
                    const overPct =
                      pt.loadPct != null && pt.loadPct > 100 ? Math.round((pt.loadPct - 100) * 10) / 10 : null;
                    const gapValue =
                      pt.gap == null
                        ? '—'
                        : pt.gap < 0
                          ? `-${fmtNum(Math.abs(pt.gap), 0)} 件`
                          : `+${fmtNum(pt.gap, 0)} 件`;
                    const reason = isFc
                      ? compactReason(pt, overPct, chartGranularity)
                      : pt.eventItems.some((item) => item.status === '已采纳')
                        ? { text: compactEventSummary(pt.eventItems, '件', 2), tone: 'warn' as const }
                        : null;
                    const title = pt.rangeTitle.replace(/\s*（.*$/, '').trim();
                    const rows: TooltipRow[] = isFc
                      ? [
                          { label: '预测需求', value: `${fmtNum(pt.forecast ?? 0, 0)} 件`, color: '#818cf8', bold: true },
                          {
                            label: '有效产能',
                            value: pt.capacity == null ? '—' : `${fmtNum(pt.capacity, 0)} 件`,
                            color: '#2dd4bf',
                          },
                          {
                            label: '供需缺口',
                            value: gapValue,
                            color: pt.isOverCap ? '#fb7185' : '#34d399',
                            bold: pt.isOverCap,
                          },
                          {
                            label: '状态判定',
                            value: pt.isOverCap ? '超产能 · 需拍板' : '产能内 · 可执行',
                            color: pt.isOverCap ? '#fb7185' : '#2dd4bf',
                          },
                        ]
                      : [{ label: '历史实绩', value: `${fmtNum(pt.actual ?? 0, 0)} 件`, color: '#cbd5e1', bold: true }];
                    return (
                      <ChartTooltipCard
                        theme="dark"
                        minWidth={210}
                        maxWidth={256}
                        title={title}
                        badge={isFc ? (overPct != null ? `超产 ${overPct}%` : '产能内') : undefined}
                        badgeTone={isFc ? (pt.isOverCap ? 'risk' : 'forecast') : 'history'}
                        rows={rows}
                        note={reason?.text}
                        noteTone={reason?.tone}
                      />
                    );
                  }}
                />
                <Area
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="confidenceRange"
                  name="P10–P90 区间"
                  fill="#6366f1"
                  fillOpacity={0.05}
                  stroke="none"
                />
                <Area
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="overCapRange"
                  name="超产能风险"
                  fill="url(#cockpitOverCapFill)"
                  stroke="none"
                />
                <Area
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="actual"
                  name="历史实绩"
                  stroke="#1e293b"
                  strokeWidth={2.2}
                  fill="url(#cockpitActualFill)"
                  dot={(props) => renderBusinessDot(props, 'history')}
                  activeDot={{ r: 5, fill: '#1e293b', stroke: '#ffffff', strokeWidth: 2 }}
                />
                <Line
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="forecastLine"
                  name="预测需求"
                  stroke="#4F46E5"
                  strokeWidth={3}
                  dot={renderForecastDot}
                  activeDot={{ r: 5, fill: '#4f46e5', stroke: '#ffffff', strokeWidth: 2 }}
                />
                <Line
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="capacity"
                  name="有效产能"
                  stroke="#0D9488"
                  strokeWidth={2.2}
                  strokeDasharray="6 4"
                  dot={false}
                  activeDot={{ r: 4.5, fill: '#0d9488', stroke: '#ffffff', strokeWidth: 2 }}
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
                {worstOverCap?.forecast != null && (
                  <>
                    <ReferenceDot
                      x={worstOverCap.axisLabel}
                      y={worstOverCap.forecast}
                      r={10}
                      fill="#f43f5e"
                      fillOpacity={0.16}
                      stroke="none"
                      isFront
                    />
                    <ReferenceDot
                      x={worstOverCap.axisLabel}
                      y={worstOverCap.forecast}
                      r={4.5}
                      fill="#f43f5e"
                      stroke="#ffffff"
                      strokeWidth={2}
                      isFront
                      label={(props) => <OverCapBadge viewBox={props.viewBox} text={worstGapBadge} />}
                    />
                  </>
                )}
                {lastForecast?.forecast != null && (
                  <ReferenceDot
                    x={lastForecast.axisLabel}
                    y={lastForecast.forecast}
                    r={0.1}
                    fill="none"
                    stroke="none"
                    label={(props) => <EndLineLabel viewBox={props.viewBox} text="预测" color="#4F46E5" />}
                  />
                )}
                {lastForecast?.capacity != null && (
                  <ReferenceDot
                    x={lastForecast.axisLabel}
                    y={lastForecast.capacity}
                    r={0.1}
                    fill="none"
                    stroke="none"
                    label={(props) => <EndLineLabel viewBox={props.viewBox} text="产能" color="#0D9488" />}
                  />
                )}
                {holidayPoint && (
                  <ReferenceLine
                    x={holidayPoint.axisLabel}
                    stroke="#ddd6fe"
                    strokeDasharray="2 4"
                    label={{ value: holidayLabel, position: 'insideBottom', fill: '#7c3aed', fontSize: 10 }}
                  />
                )}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </section>

        <aside className="card cockpit-diagnosis">
          <div className="cockpit-diagnosis-head">
            <span className="cockpit-eyebrow">经营诊断</span>
            <span className="cockpit-diagnosis-window">未来 12 周优先拍板</span>
            <span className={`pill ${worstOverCap ? 'pill-risk' : 'pill-ok'} cockpit-diagnosis-badge`}>
              {worstOverCap ? '需拍板' : '基本平衡'}
            </span>
          </div>
          <h3 className="cockpit-diagnosis-title">今天的拍板顺序</h3>
          <p className={`cockpit-diagnosis-line cockpit-diagnosis-conclusion ${worstOverCap ? 'is-alert' : ''}`}>
            {diagnosisConclusion}
          </p>
          <p className="cockpit-diagnosis-scope">
            {chartHorizon > 12
              ? `主图展示 ${horizonLabel}，图中缺口徽章取全展望期最大点；本栏结论与风险卡均按未来 12 周口径`
              : '主图与本栏同为未来 12 周口径，数字可直接对齐'}
          </p>

          <div className="cockpit-risk-list">
            {decisionItems.map((risk, idx) => {
              const action = decisionAction(risk.route, idx);
              return (
                <button
                  key={`${risk.title}-${idx}`}
                  type="button"
                  className={`cockpit-risk-item ${idx === 0 ? 'is-primary' : ''}`}
                  onClick={action.onClick}
                >
                  <span className={`pill ${riskPillClass(risk.level)} cockpit-risk-level`}>{idx + 1}</span>
                  <span className="cockpit-risk-copy">
                    <strong>{compactRiskTitle(risk.title)}</strong>
                    <span className="cockpit-risk-meta">
                      <span className="cockpit-risk-detail">{risk.detail}</span>
                      <span className="cockpit-risk-action">{action.label}</span>
                    </span>
                  </span>
                </button>
              );
            })}
            {!decisionItems.length && <div className="empty-state">当前无需要拍板的重大事项</div>}
          </div>

          <div className="cockpit-action-stack">
            <button className="btn btn-primary cockpit-action-primary" onClick={openGlobalSim}>
              带入「模拟经营」推演 →
            </button>
            <button
              className="btn btn-soft"
              onClick={() =>
                askAiWith('请从总经理视角给我做一份今日经营简报：全公司最大的成绩、最大的风险是什么，接下来管理层最该定哪几个方向？')
              }
            >
              AI 经营简报分析
            </button>
          </div>

          {simState.active && (
            <div className="cockpit-diagnosis-note">模拟草稿生效中：以上数字仅为推演，发布后才会覆盖生效计划。</div>
          )}
        </aside>
      </div>

      <div className="cockpit-bottom-grid">
        <section className="card">
          <div className="card-head">
            <h3 className="card-title">
              本周各产线执行负荷
              <InfoTip text="按当前生效排程的本周已排工时÷可用工时；>90% 红、75–90% 黄、<75% 绿，点击任意产线进入智能排产。" />
            </h3>
            <button className="btn btn-sm btn-soft" onClick={() => navigate('/aps')}>
              去排产 →
            </button>
          </div>
          {data.line_loads.map((ln) => (
            <div
              key={ln.line_code}
              className="bar-row"
              style={{ cursor: 'pointer' }}
              onClick={() => navigate('/aps')}
              title={`${ln.line_name}：已排 ${ln.scheduled_hours}h / 可用 ${ln.available_hours}h`}
            >
              <span className="bar-label">{ln.line_name}</span>
              <div className="bar-track">
                <div className="bar-fill" style={{ width: `${Math.min(100, ln.load_pct)}%`, background: loadColor(ln.load_pct) }} />
              </div>
              <span className="bar-val" style={{ color: loadColor(ln.load_pct) }}>{ln.load_pct}%</span>
            </div>
          ))}
          {!data.line_loads.length && <div className="empty-state">暂无产线负荷数据</div>}
          <div className="cockpit-card-footnote">
            已排 {fmtNum(kpis.aps_scheduled_hours, 1)}h / 可用 {fmtNum(kpis.aps_available_hours, 1)}h · 缺料待排{' '}
            {kpis.shortage_work_orders} 单
          </div>
        </section>

        <section className="card">
          <div className="card-head">
            <h3 className="card-title">
              分品类预测盘子
              <InfoTip text="当前生效版本未来 12 周预测需求按品类汇总，占比用于判断资源该往哪些品类倾斜。" />
            </h3>
            <button className="btn btn-sm btn-soft" onClick={() => navigate('/demand')}>
              看预测明细 →
            </button>
          </div>
          {data.category_mix.map((c) => (
            <div key={c.category} className="bar-row">
              <span className="bar-label">{c.category}</span>
              <div className="bar-track">
                <div className="bar-fill" style={{ width: `${Math.min(100, c.share_pct)}%`, background: '#4f46e5' }} />
              </div>
              <span className="bar-val">
                {fmtNum(c.qty, 0)} · {c.share_pct}%
              </span>
            </div>
          ))}
          {!data.category_mix.length && <div className="empty-state">暂无品类预测数据</div>}
        </section>
      </div>
    </div>
  );
}
