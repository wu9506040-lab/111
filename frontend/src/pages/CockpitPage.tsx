import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceArea,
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
  formatQtyAxis,
  TimeGranularity,
  TooltipRow,
} from '../components/ChartUtils';
import { InfoTip } from '../components/InfoTip';
import { useAppContext } from '../store/AppContext';

interface CockpitData {
  version: string;
  aps_version: string;
  mode: string;
  factory: string;
  kpis: {
    forecast_12w_total: number;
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

export default function CockpitPage() {
  const { version, factory, mode, refreshTick, meta, simState, openGlobalSim, askAiWith } = useAppContext();
  const navigate = useNavigate();
  const [data, setData] = useState<CockpitData | null>(null);
  const [chartGranularity, setChartGranularity] = useState<TimeGranularity>('month');
  const [chartHorizon, setChartHorizon] = useState<number>(12);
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
    return () => {
      alive = false;
    };
  }, [version, factory, mode, chartHorizon, refreshTick]);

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

  const chartData = useMemo<CockpitChartPoint[]>(() => {
    const rawWape = data?.kpis.backtest_wape_pct;
    const spread = Math.min(0.25, Math.max(0.01, Number.isFinite(rawWape) ? Number(rawWape) / 100 : 0.12));
    const historyKeys = chartPoints.filter((p) => p.phase === 'history').map((p) => p.key);
    const boundaryKey = historyKeys[historyKeys.length - 1];
    return chartPoints.map((point) => {
      const forecast = point.forecast;
      const isBoundary = boundaryKey != null && point.key === boundaryKey && point.actual != null;
      const confidenceRange =
        point.phase === 'forecast' && forecast != null && Number.isFinite(forecast)
          ? ([
              Math.max(0, Math.round(forecast * (1 - spread))),
              Math.round(forecast * (1 + spread)),
            ] as [number, number])
          : isBoundary
            ? ([Number(point.actual), Number(point.actual)] as [number, number])
            : null;
      const overCapRange =
        point.isOverCap && point.capacity != null && forecast != null && forecast > point.capacity
          ? ([Math.round(point.capacity), Math.round(forecast)] as [number, number])
          : null;
      return { ...point, confidenceRange, overCapRange };
    });
  }, [chartPoints, data?.kpis.backtest_wape_pct]);

  const historyPoints = chartPoints.filter((p) => p.phase === 'history');
  const forecastPoints = chartPoints.filter((p) => p.phase === 'forecast');
  const lastHistory = historyPoints[historyPoints.length - 1];
  const lastForecast = forecastPoints[forecastPoints.length - 1];
  const hasOverCap = forecastPoints.some((p) => p.isOverCap);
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

  const forecastTags = forecastPoints
    .map((point) => {
      if (point.explainNote.includes('节假日') || point.explainNote.includes('春节')) {
        return { key: `${point.key}-holiday`, label: `${point.axisLabel} 节假日`, tone: 'holiday' };
      }
      if (point.eventDelta != null && point.eventDelta >= 0.5) {
        return {
          key: `${point.key}-event`,
          label: `${point.axisLabel} 事件 +${fmtNum(point.eventDelta, 0)}`,
          tone: 'event',
        };
      }
      return null;
    })
    .filter((tag): tag is { key: string; label: string; tone: string } => tag != null);
  const eventTags = [
    ...forecastTags.filter((tag) => tag.tone === 'holiday'),
    ...forecastTags.filter((tag) => tag.tone !== 'holiday'),
  ].slice(0, 4);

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
    if (idx === 0) return { label: '进模拟测算 →', onClick: openGlobalSim };
    if (route === '/sop') return { label: '看缺货建议 →', onClick: () => navigate('/sop') };
    if (route === '/aps') return { label: '看排产影响 →', onClick: () => navigate('/aps') };
    return { label: '去确认异常 →', onClick: () => navigate(toCockpitRoute(route)) };
  };

  const boundaryKey = lastHistory?.key;
  const renderBoundaryDot = (props: { cx?: number; cy?: number; payload?: unknown }) => {
    const point = props.payload as BalancedChartPoint | undefined;
    if (!boundaryKey || point?.key !== boundaryKey || props.cx == null || props.cy == null) return <g />;
    return <circle cx={props.cx} cy={props.cy} r={4.2} fill="#ffffff" stroke="#334155" strokeWidth={2} />;
  };

  const diagnosisLead = worstOverCap
    ? `预测期平均负荷 ${kpis.forecast_load_pct}%，${worstOverCap.axisLabel} 缺口 ${fmtNum(Math.abs(worstOverCap.gap ?? 0), 0)} 件（负荷 ${worstOverCap.loadPct ?? '—'}%），是当前最大供需矛盾。`
    : `预测期平均负荷 ${kpis.forecast_load_pct}%，当前未出现超产能月份，重点转向交付与齐套。`;
  const diagnosisTail = `${kpis.shortage_work_orders} 单工单缺料未排，库存平均覆盖 ${kpis.inventory_coverage_days} 天；先锁定「${firstRisk?.title || '关键物料'}」，再决定备库、加班或外协。`;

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
        <div className={`cockpit-kpi-cell ${simOn('demand') ? 'is-simulated' : ''}`}>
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

        <div className="cockpit-kpi-cell">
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

        <div className={`cockpit-kpi-cell ${simOn('aps') ? 'is-simulated' : ''}`}>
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
          onClick={() => navigate('/sop')}
          onKeyDown={(event) => {
            if (event.key === 'Enter' || event.key === ' ') {
              event.preventDefault();
              navigate('/sop');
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
                  text="灰线为历史实绩，靛紫线为滚动预测需求，灰点线为算法基线，青绿虚线为同期有效产能上限；淡紫半透明带为按回测 WAPE 估算的 P10–P90 区间，珊瑚红包络为预测高于产能的风险区域。按月使用自然月日历天口径，切换跨度只影响图表，不影响上方 12 周主 KPI。"
                />
              </h3>
              <p className="cockpit-chart-subtitle">实绩 / 滚动预测 / 产能上限 · 置信区间与超产风险同图判读</p>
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
            <span className="cockpit-legend-item"><i className="cockpit-legend-line is-baseline" />算法基线</span>
            <span className="cockpit-legend-item"><i className="cockpit-legend-line is-capacity" />有效产能</span>
            <span className="cockpit-legend-item"><i className="cockpit-legend-band is-confidence" />P10–P90 区间</span>
            {hasOverCap && <span className="cockpit-legend-item"><i className="cockpit-legend-band is-risk" />超产能风险</span>}
          </div>

          <div className="cockpit-chart-canvas">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartData} margin={{ top: 24, right: 18, left: 6, bottom: 4 }}>
                <defs>
                  <linearGradient id="cockpitActualFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#334155" stopOpacity={0.12} />
                    <stop offset="100%" stopColor="#334155" stopOpacity={0} />
                  </linearGradient>
                  <linearGradient id="cockpitOverCapFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#f43f5e" stopOpacity={0.26} />
                    <stop offset="100%" stopColor="#f43f5e" stopOpacity={0.06} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                {lastHistory && lastForecast && (
                  <ReferenceArea
                    x1={lastHistory.axisLabel}
                    x2={lastForecast.axisLabel}
                    fill="#f5f3ff"
                    fillOpacity={0.46}
                    ifOverflow="extendDomain"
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
                    const momText = pt.momPct == null
                      ? '—'
                      : `MoM ${pt.momPct >= 0 ? '+' : ''}${pt.momPct.toFixed(1)}%`;
                    const gapText = pt.gap == null
                      ? '—'
                      : pt.gap < 0
                        ? `缺口 ${fmtNum(Math.abs(pt.gap), 0)} 件`
                        : `富余 +${fmtNum(pt.gap, 0)} 件`;
                    const overPct = pt.loadPct != null && pt.loadPct > 100
                      ? Math.round((pt.loadPct - 100) * 10) / 10
                      : null;
                    const rows: TooltipRow[] = isFc
                      ? [
                          { label: '预测需求', value: `${fmtNum(pt.forecast || 0, 0)} 件`, color: '#818cf8', bold: true },
                          ...(pt.baseline != null ? [{ label: '算法基线', value: `${fmtNum(pt.baseline, 0)} 件`, color: '#94a3b8' }] : []),
                          ...(pt.eventDelta != null && Math.abs(pt.eventDelta) >= 0.5
                            ? [{ label: '事件/因子净增减', value: `${pt.eventDelta > 0 ? '+' : ''}${fmtNum(pt.eventDelta, 0)} 件`, color: '#fbbf24' }]
                            : []),
                          ...(pt.capacity != null ? [{ label: '有效产能', value: `${fmtNum(pt.capacity, 0)} 件`, color: '#2dd4bf' }] : []),
                          ...(pt.loadPct != null
                            ? [{ label: '产能负荷', value: `${pt.loadPct}%`, color: pt.isOverCap ? '#fb7185' : '#2dd4bf', bold: pt.isOverCap }]
                            : []),
                          { label: '供需缺口', value: gapText, color: pt.isOverCap ? '#fb7185' : '#34d399', bold: pt.isOverCap },
                          { label: '环比', value: momText, color: '#cbd5e1' },
                        ]
                      : [
                          { label: '历史实绩', value: `${fmtNum(pt.actual || 0, 0)} 件`, color: '#cbd5e1', bold: true },
                          { label: '环比', value: momText, color: '#94a3b8' },
                        ];
                    const noteTone: 'risk' | 'warn' | 'ok' | 'neutral' = !isFc
                      ? 'neutral'
                      : pt.isOverCap
                        ? 'risk'
                        : pt.explainNote.includes('节假日')
                          ? 'warn'
                          : 'ok';
                    return (
                      <ChartTooltipCard
                        theme="dark"
                        title={pt.rangeTitle}
                        badge={isFc ? (overPct != null ? `超产 ${overPct}%` : '预测') : '实绩'}
                        badgeTone={isFc ? (pt.isOverCap ? 'risk' : 'forecast') : 'history'}
                        rows={rows}
                        note={pt.explainNote}
                        noteTone={noteTone}
                        footer={isFc ? (pt.isOverCap ? '珊瑚红包络 = 预测高于产能的风险区间' : '供需处于产能包络内') : '已确认实绩 · 作为预测基线参照'}
                        footerTone={isFc ? (pt.isOverCap ? 'risk' : 'ok') : 'neutral'}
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
                  fillOpacity={0.09}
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
                  stroke="#334155"
                  strokeWidth={2.2}
                  fill="url(#cockpitActualFill)"
                  dot={false}
                  activeDot={{ r: 5, fill: '#334155', stroke: '#ffffff', strokeWidth: 2 }}
                />
                <Line
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="baselineLine"
                  name="算法基线"
                  stroke="#94A3B8"
                  strokeWidth={1.6}
                  strokeDasharray="2 4"
                  dot={false}
                />
                <Line
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="forecastLine"
                  name="预测需求"
                  stroke="#4F46E5"
                  strokeWidth={2.8}
                  dot={renderBoundaryDot}
                  activeDot={{ r: 5, fill: '#4f46e5', stroke: '#ffffff', strokeWidth: 2 }}
                />
                <Line
                  isAnimationActive={false}
                  type="monotone"
                  dataKey="capacity"
                  name="有效产能"
                  stroke="#0D9488"
                  strokeWidth={2}
                  strokeDasharray="6 4"
                  dot={false}
                  activeDot={{ r: 4.5, fill: '#0d9488', stroke: '#ffffff', strokeWidth: 2 }}
                />
                {lastHistory && (
                  <ReferenceLine
                    x={lastHistory.axisLabel}
                    stroke="#a78bfa"
                    strokeDasharray="4 4"
                    label={{ value: '今天 / 预测 →', position: 'insideTopRight', fill: '#6d28d9', fontSize: 10, fontWeight: 600 }}
                  />
                )}
              </ComposedChart>
            </ResponsiveContainer>
          </div>

          {eventTags.length > 0 && (
            <div className="cockpit-event-strip" aria-label="周期事件提示">
              <span className="cockpit-event-label">事件</span>
              {eventTags.map((tag) => (
                <span key={tag.key} className={`cockpit-event-tag is-${tag.tone}`}>
                  {tag.label}
                </span>
              ))}
            </div>
          )}
        </section>

        <aside className="card cockpit-diagnosis">
          <div className="cockpit-diagnosis-head">
            <span className="cockpit-eyebrow">经营诊断</span>
            <span className={`pill ${worstOverCap ? 'pill-risk' : 'pill-ok'} cockpit-diagnosis-badge`}>
              {worstOverCap ? '需拍板' : '基本平衡'}
            </span>
          </div>
          <h3 className="cockpit-diagnosis-title">今天的拍板顺序</h3>
          <p className={`cockpit-diagnosis-line ${worstOverCap ? 'is-alert' : ''}`}>
            <strong>核心矛盾：</strong>
            {diagnosisLead}
          </p>
          <p className="cockpit-diagnosis-line">
            <strong>执行卡点：</strong>
            {diagnosisTail}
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
                    <strong>{risk.title}</strong>
                    <small>{risk.detail}</small>
                  </span>
                  <span className="cockpit-risk-action">{action.label}</span>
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
