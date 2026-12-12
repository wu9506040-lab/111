import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Bar,
  CartesianGrid,
  Cell,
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

const CHART_HORIZONS = [
  { label: '展望 12 周', weeks: 12 },
  { label: '展望 27 周', weeks: 27 },
];

function loadColor(pct: number): string {
  if (pct > 90) return 'var(--risk, #dc2626)';
  if (pct >= 75) return 'var(--warn, #d97706)';
  return 'var(--ok, #059669)';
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
    return buildBalancedTimeSeries(raw, chartGranularity, chartHorizon);
  }, [data, chartGranularity, chartHorizon]);

  const forecastPoints = chartPoints.filter((p) => p.phase === 'forecast');
  const firstForecast = forecastPoints[0];
  const lastForecast = forecastPoints[forecastPoints.length - 1];
  const hasOverCap = forecastPoints.some((p) => p.isOverCap);
  const denseMonthAxis = chartGranularity === 'month' && chartPoints.length <= 15;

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

  const decisionAction = (route: string, idx: number) => {
    if (idx === 0) return { label: '进模拟测算 →', onClick: openGlobalSim };
    if (route === '/sop') return { label: '看缺货建议 →', onClick: () => navigate('/sop') };
    if (route === '/aps') return { label: '看排产影响 →', onClick: () => navigate('/aps') };
    return { label: '去确认异常 →', onClick: () => navigate(route as any) };
  };

  return (
    <div>
      <div className="page-head">
        <div>
          <h1 style={{ display: 'flex', alignItems: 'center' }}>
            公司经营与产销总览
            <InfoTip
              title="经营总览驾驶舱"
              text={`${meta?.enterprise.enterprise_name || '全公司'}全局经营大盘：12 周需求盘子、本周执行与预测负荷、交付与齐套风险，数字与排产页、模拟经营条同口径。`}
            />
          </h1>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button
            className="btn btn-soft"
            onClick={() =>
              askAiWith('请从总经理视角给我做一份今日经营简报：全公司最大的成绩、最大的风险是什么，接下来管理层最该定哪几个方向？')
            }
          >
            经营简报分析
          </button>
        </div>
      </div>

      {/* 1. 极简版本同步条 */}
      <div className="card" style={{ marginBottom: 14, padding: '10px 16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 12 }}>
          <span className="pill pill-brand">版本同步</span>
          <span>
            需求预测：<strong>{data.version || '—'}</strong>
          </span>
          <span style={{ color: 'var(--line)' }}>|</span>
          <span>
            正式排产：<strong>{kpis.aps_version || data.aps_version || '—'}</strong>
          </span>
          <span style={{ color: 'var(--line)' }}>|</span>
          <span style={{ color: 'var(--muted)' }}>库存与齐套：实时水位同步</span>
          <span style={{ color: 'var(--line)' }}>|</span>
          <span style={{ color: 'var(--muted)' }}>
            视角：<strong style={{ color: 'var(--ink)' }}>{factoryLabel}</strong>
          </span>
          {simState.active && (
            <span className="pill pill-warn" style={{ marginLeft: 'auto' }}>
              模拟中 · 改动未发布
            </span>
          )}
        </div>
      </div>

      {/* 2. 四张经营级 KPI */}
      <div className="kpi-grid-4">
        <div className="kpi-card" style={{ position: 'relative' }}>
          {simOn('demand') && <span className="pill pill-warn" style={{ position: 'absolute', top: 10, right: 12, fontSize: 10 }}>模拟</span>}
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              未来 12 周预测总量
              <InfoTip text="直接汇总当前生效预测版本未来 12 周的周度预测值，与智能排产页、模拟经营条使用同一个数字口径。" />
            </span>
          </div>
          <div className="kpi-value" style={{ color: simOn('demand') ? '#b45309' : 'var(--ink)' }}>
            {fmtNum(forecastValue, 0)}
          </div>
          <div className="kpi-meta">
            未来 12 周 · 与排产/模拟同口径
            {simOn('demand') && forecastBefore != null && (
              <span style={{ color: '#b45309' }}>（原 {fmtNum(forecastBefore, 0)}）</span>
            )}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              本周执行负荷 / 预测负荷
              <InfoTip text="本周执行负荷＝当前生效排程已排工时÷可用工时；预测负荷＝未来 12 周预测需求÷同期有效产能。" />
            </span>
          </div>
          <div className="kpi-value" style={{ color: kpis.week_load_pct > 95 ? 'var(--risk)' : 'var(--ink)' }}>
            {kpis.week_load_pct}%
          </div>
          <div className="kpi-meta">
            预测期平均 {kpis.forecast_load_pct}% · 常规周峰值 {kpis.forecast_load_peak_pct}%
            {kpis.forecast_load_peak_is_holiday && kpis.forecast_load_holiday_peak_week
              ? `（${kpis.forecast_load_holiday_peak_week} ${kpis.forecast_load_holiday_label || '节假日周'}除外）`
              : kpis.forecast_load_peak_week
                ? `（${kpis.forecast_load_peak_week} 当周）`
                : ''}
          </div>
        </div>

        <div className="kpi-card" style={{ position: 'relative' }}>
          {simOn('aps') && <span className="pill pill-warn" style={{ position: 'absolute', top: 10, right: 12, fontSize: 10 }}>模拟</span>}
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              本周预计准时交付率
              <InfoTip text="按当前生效排程的预计完工时间与承诺交期核对得出；模拟态下为推演值，插单场景为估算值，发布重排后以生效排程为准。" />
            </span>
          </div>
          <div className="kpi-value" style={{ color: otdValue >= 85 ? 'var(--ok)' : 'var(--warn)' }}>
            {otdValue}%
            {simOn('aps') && otdBefore != null && (
              <span style={{ fontSize: 12, color: 'var(--muted)', marginLeft: 6 }}>原 {otdBefore}%</span>
            )}
          </div>
          <div className="kpi-meta">
            准时 {kpis.aps_on_time_jobs ?? '—'}/{kpis.aps_total_jobs ?? '—'} 单 · 排产延期 {lateValue} 单
            {simOn('aps') && lateBefore != null && <span>（原 {lateBefore} 单）</span>}
            {isInsertEstimate && simOn('aps') && <span style={{ color: '#b45309' }}> · 插单估算</span>}
            <span> · 缺料未排 {kpis.shortage_work_orders} 单（计入未按期）</span>
          </div>
        </div>

        <div
          className="kpi-card"
          style={{ position: 'relative', cursor: 'pointer' }}
          onClick={() => navigate('/sop')}
          title="点击查看库存与齐套明细"
        >
          {simOn('inventory') && <span className="pill pill-warn" style={{ position: 'absolute', top: 10, right: 12, fontSize: 10 }}>模拟</span>}
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              库存与齐套预警
              <InfoTip text="成品按现有库存除以未来周均预测销量折算可售天数；原料按工单需求与在库/在途差额识别缺料风险。" />
            </span>
          </div>
          <div className="kpi-value" style={{ color: kpis.low_inventory_skus > 0 ? 'var(--risk)' : 'var(--ok)' }}>
            {kpis.low_inventory_skus} 款
          </div>
          <div className="kpi-meta">
            成品低水位 / 缺货 · {kpis.shortage_materials} 种原料缺料风险
          </div>
          <div className="kpi-meta" style={{ color: 'var(--muted)' }}>
            平均覆盖 {kpis.inventory_coverage_days} 天 · 点击看齐套建议 →
          </div>
        </div>
      </div>

      <div className="grid-12">
        {/* 3. 左：需求预测 vs 有效产能 */}
        <div className="card col-7">
          <div className="card-head" style={{ alignItems: 'center', marginBottom: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                公司需求预测 vs 有效产能
                <InfoTip
                  title="图表口径"
                  text="柱为预测需求量，绿色虚线为同期有效产能上限；按周或按自然月（按日历天数折算）聚合。切换跨度只影响图表，不影响上方 12 周主 KPI。"
                />
              </h3>
            </div>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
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
          <div style={{ display: 'flex', gap: 14, fontSize: 11, color: 'var(--muted)', marginBottom: 6, flexWrap: 'wrap' }}>
            <span><span style={{ display: 'inline-block', width: 8, height: 8, background: '#94a3b8', borderRadius: 2, marginRight: 4 }} />历史实绩</span>
            <span><span style={{ display: 'inline-block', width: 8, height: 8, background: '#7c3aed', borderRadius: 2, marginRight: 4 }} />预测需求</span>
            <span><span style={{ display: 'inline-block', width: 14, height: 0, borderTop: '2px solid #059669', marginRight: 4, verticalAlign: 'middle' }} />有效产能</span>
            {hasOverCap && (
              <span><span style={{ display: 'inline-block', width: 8, height: 8, background: '#ef4444', borderRadius: 2, marginRight: 4 }} />超产能预警</span>
            )}
          </div>
          <div style={{ height: 300 }}>
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={chartPoints} margin={{ top: 22, right: 18, left: 6, bottom: 6 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                {firstForecast && lastForecast && (
                  <ReferenceArea
                    x1={firstForecast.axisLabel}
                    x2={lastForecast.axisLabel}
                    fill="#f5f3ff"
                    fillOpacity={0.55}
                    ifOverflow="extendDomain"
                  />
                )}
                <XAxis
                  dataKey="axisLabel"
                  interval={denseMonthAxis ? 0 : 'preserveStartEnd'}
                  minTickGap={denseMonthAxis ? 0 : 22}
                  tick={{ fontSize: 11, fill: '#475569' }}
                  tickLine={false}
                  axisLine={{ stroke: '#cbd5e1' }}
                />
                <YAxis
                  tick={{ fontSize: 11, fill: '#475569' }}
                  tickFormatter={(v: number) => formatQtyAxis(v)}
                  tickLine={false}
                  axisLine={false}
                  width={52}
                />
                <Tooltip
                  content={({ active, payload }) => {
                    if (!active || !payload || !payload.length) return null;
                    const pt = payload[0]?.payload as BalancedChartPoint | undefined;
                    if (!pt) return null;
                    const isFc = pt.phase === 'forecast';
                    const momText = pt.momPct == null
                      ? '—'
                      : `MoM ${pt.momPct >= 0 ? '+' : ''}${pt.momPct.toFixed(1)}%`;
                    const rows: TooltipRow[] = isFc
                      ? [
                          { label: '预测需求', value: `${fmtNum(pt.forecast || 0, 0)} 件`, color: pt.isOverCap ? '#dc2626' : '#7c3aed', bold: true },
                          ...(pt.baseline != null ? [{ label: '算法基线', value: `${fmtNum(pt.baseline, 0)} 件`, color: '#a78bfa' }] : []),
                          ...(pt.eventDelta != null && Math.abs(pt.eventDelta) >= 0.5
                            ? [{ label: '事件/因子净增减', value: `${pt.eventDelta > 0 ? '+' : ''}${fmtNum(pt.eventDelta, 0)} 件`, color: '#f59e0b' }]
                            : []),
                          { label: '较上期环比', value: momText, color: '#64748b' },
                          ...(pt.capacity != null ? [{ label: '有效产能', value: `${fmtNum(pt.capacity, 0)} 件`, color: '#059669' }] : []),
                          ...(pt.loadPct != null
                            ? [{ label: '负荷率', value: `${pt.loadPct}%`, color: pt.isOverCap ? '#dc2626' : '#059669', bold: pt.isOverCap }]
                            : []),
                        ]
                      : [
                          { label: '历史实绩', value: `${fmtNum(pt.actual || 0, 0)} 件`, color: '#475569', bold: true },
                          { label: '较上期环比', value: momText, color: '#64748b' },
                        ];
                    const footer = isFc
                      ? pt.capacity == null
                        ? '未配置同期有效产能口径'
                        : pt.gap != null && pt.gap < 0
                          ? `缺口 ${fmtNum(Math.abs(pt.gap), 0)} 件 · 负荷 ${pt.loadPct ?? '—'}%`
                          : `富余 +${fmtNum(pt.gap || 0, 0)} 件 · 负荷 ${pt.loadPct ?? '—'}%`
                      : '实绩已确认 · 作为预测基线参照';
                    const noteTone: 'risk' | 'warn' | 'ok' | 'neutral' = !isFc
                      ? 'neutral'
                      : pt.isOverCap
                        ? 'risk'
                        : pt.explainNote.includes('节假日')
                          ? 'warn'
                          : 'ok';
                    return (
                      <ChartTooltipCard
                        title={pt.rangeTitle}
                        badge={isFc ? (pt.isOverCap ? '预测 · 超产能' : '预测') : '实绩'}
                        badgeTone={isFc ? (pt.isOverCap ? 'risk' : 'forecast') : 'history'}
                        rows={rows}
                        note={pt.explainNote}
                        noteTone={noteTone}
                        footer={footer}
                        footerTone={isFc ? (pt.isOverCap ? 'risk' : 'ok') : 'neutral'}
                      />
                    );
                  }}
                />
                <Bar isAnimationActive={false} dataKey="actual" name="历史实绩" stackId="demand" fill="#94a3b8" radius={[6, 6, 0, 0]} maxBarSize={32} />
                <Bar isAnimationActive={false} dataKey="forecast" name="预测需求" stackId="demand" radius={[6, 6, 0, 0]} maxBarSize={32}>
                  {chartPoints.map((pt) => (
                    <Cell
                      key={pt.key}
                      fill={pt.isOverCap ? '#ef4444' : '#7c3aed'}
                      stroke={pt.isOverCap ? '#b91c1c' : undefined}
                      strokeWidth={pt.isOverCap ? 1.5 : 0}
                    />
                  ))}
                </Bar>
                <Line
                  isAnimationActive={false}
                  type="linear"
                  dataKey="capacity"
                  name="有效产能"
                  stroke="#059669"
                  strokeWidth={2.2}
                  dot={{ r: 3.5, fill: '#fff', stroke: '#059669', strokeWidth: 2 }}
                  activeDot={{ r: 5.5, fill: '#059669', stroke: '#fff', strokeWidth: 2 }}
                />
                {firstForecast && (
                  <ReferenceLine
                    x={firstForecast.axisLabel}
                    stroke="#a78bfa"
                    strokeDasharray="4 4"
                    label={{ value: '预测 →', position: 'insideTopRight', fill: '#7c3aed', fontSize: 10, fontWeight: 600 }}
                  />
                )}
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* 4. 右：本周各产线执行负荷 */}
        <div className="card col-5">
          <div className="card-head" style={{ marginBottom: 10 }}>
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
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
          <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 8 }}>
            已排 {fmtNum(kpis.aps_scheduled_hours, 1)}h / 可用 {fmtNum(kpis.aps_available_hours, 1)}h · 缺料待排{' '}
            {kpis.shortage_work_orders} 单
          </div>
        </div>

        {/* 5. 左下：分品类预测盘子 */}
        <div className="card col-5">
          <div className="card-head" style={{ marginBottom: 10 }}>
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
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
                <div className="bar-fill" style={{ width: `${Math.min(100, c.share_pct)}%`, background: '#7c3aed' }} />
              </div>
              <span className="bar-val">
                {fmtNum(c.qty, 0)} · {c.share_pct}%
              </span>
            </div>
          ))}
          {!data.category_mix.length && <div className="empty-state">暂无品类预测数据</div>}
        </div>

        {/* 6. 右下：Top 3 决策事项 */}
        <div className="card col-7">
          <div className="card-head" style={{ marginBottom: 10 }}>
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
              需管理层关注与拍板
              <InfoTip text="只保留最影响交付与现金的三件事，每条一个直达动作；要试不同做法直接进模拟测算，不动生效计划。" />
            </h3>
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {decisionItems.map((r, i) => {
              const action = decisionAction(r.route, i);
              return (
                <div
                  key={`${r.title}-${i}`}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 10,
                    padding: '10px 12px',
                    border: '1px solid var(--line)',
                    borderRadius: 10,
                    background: i === 0 ? '#fffbeb' : '#fff',
                  }}
                >
                  <span
                    className={`pill ${r.level === '高' ? 'pill-risk' : r.level === '中' ? 'pill-warn' : 'pill-ok'}`}
                    style={{ flexShrink: 0, fontSize: 10 }}
                  >
                    {i + 1}
                  </span>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div
                      style={{
                        fontSize: 13,
                        fontWeight: 600,
                        color: 'var(--ink)',
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                      title={r.title}
                    >
                      {r.title}
                    </div>
                    <div
                      style={{
                        fontSize: 11.5,
                        color: 'var(--muted)',
                        whiteSpace: 'nowrap',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                      }}
                      title={r.detail}
                    >
                      {r.detail}
                    </div>
                  </div>
                  <button className="btn btn-sm btn-soft" style={{ flexShrink: 0 }} onClick={action.onClick}>
                    {action.label}
                  </button>
                </div>
              );
            })}
            {!decisionItems.length && <div className="empty-state">当前无需要拍板的重大事项</div>}
          </div>
          {simState.active && (
            <div style={{ marginTop: 8, fontSize: 11, color: '#b45309' }}>
              模拟草稿生效中：以上数字仅为推演，发布后才会覆盖生效计划。
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
