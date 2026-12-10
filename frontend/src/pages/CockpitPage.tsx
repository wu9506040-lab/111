import { useEffect, useMemo, useState } from 'react';
import {
  Area,
  Bar,
  CartesianGrid,
  ComposedChart,
  LabelList,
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
  ChartLegendBar,
  ChartTooltipCard,
  defaultHorizonForGranularity,
  formatCompactQty,
  formatQtyAxis,
  GRANULARITY_LABELS,
  HORIZON_PRESETS,
  niceAxisUpper,
  TimeGranularity,
} from '../components/ChartUtils';
import DecisionOptionsPanel from '../components/DecisionOptionsPanel';
import { SparklesIcon } from '../components/Icons';
import { InfoTip } from '../components/InfoTip';
import { ExecutiveSandboxModal, SopBriefingModal } from '../components/Phase9Panels';
import { WhiteBoxDrawer, WhiteBoxTarget, WhyButton } from '../components/WhiteBoxDrawer';
import { useAppContext } from '../store/AppContext';

interface CockpitData {
  version: string;
  mode: string;
  factory: string;
  kpis: {
    backtest_accuracy_pct: number;
    backtest_wape_pct: number;
    fva_pt: number;
    plan_achieve_pct: number;
    aps_otd_pct: number;
    aps_load_pct: number;
    aps_scheduled_hours: number;
    aps_available_hours: number;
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
  factory_loads: {
    factory_code: string;
    factory_name: string;
    scheduled_hours: number;
    available_hours: number;
    load_pct: number;
  }[];
  heatmap_weeks: string[];
  heatmap: {
    line_code: string;
    line_name: string;
    factory_code: string;
    cells: { week: string; label: string; load_pct: number }[];
  }[];
  risks: { title: string; detail: string; level: string; route: string }[];
  today_actions: { title: string; action_label: string; route: string }[];
}

function heatClass(pct: number): string {
  if (pct >= 110) return 'heat-crit';
  if (pct >= 95) return 'heat-hot';
  if (pct >= 80) return 'heat-warn';
  return 'heat-ok';
}

export default function CockpitPage() {
  const { version, factory, mode, refreshTick, askAiWith, meta } = useAppContext();
  const [data, setData] = useState<CockpitData | null>(null);
  const [showLineHeatmap, setShowLineHeatmap] = useState(false);
  const [granularity, setGranularity] = useState<TimeGranularity>('month');
  const [horizonWeeks, setHorizonWeeks] = useState<number>(27);
  const [chartView, setChartView] = useState<'chart' | 'table'>('chart');
  const [showBaseline, setShowBaseline] = useState(false);
  const [sandboxOpen, setSandboxOpen] = useState(false);
  const [briefingOpen, setBriefingOpen] = useState(false);
  const [explainTarget, setExplainTarget] = useState<WhiteBoxTarget | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    setError('');
    apiGet<CockpitData>('/cockpit/overview', {
      version: version || undefined,
      factory,
      mode,
      horizon_weeks: horizonWeeks,
    })
      .then((res) => {
        if (!alive) return;
        setData(res);
      })
      .catch((e) => {
        if (alive) setError((e as Error).message);
      });
    return () => {
      alive = false;
    };
  }, [version, factory, mode, horizonWeeks, refreshTick]);

  const activeTrendPoints = useMemo<BalancedChartPoint[]>(() => {
    const raw = (data?.trend || []).map((t) => ({
      week: t.week,
      phase: (t.phase === 'forecast' ? 'forecast' : 'history') as 'history' | 'forecast',
      actual: t.actual,
      baseline: t.baseline,
      forecast: t.forecast,
      capacity: t.capacity,
    }));
    return buildBalancedTimeSeries(raw, granularity, horizonWeeks);
  }, [data, granularity, horizonWeeks]);

  const forecastPoints = useMemo(() => activeTrendPoints.filter((t) => t.phase === 'forecast'), [activeTrendPoints]);
  const visibleChartPoints = activeTrendPoints;
  const horizonOptions = HORIZON_PRESETS[granularity];
  const currentHorizonLabel = horizonOptions.find((o) => o.weeks === horizonWeeks)?.label || horizonOptions[0].label;
  const periodUnit = granularity === 'year' ? '年' : granularity === 'month' ? '月' : '周';

  if (error) return <div className="banner banner-err">加载经营总览失败：{error}</div>;
  if (!data) return <div className="banner banner-info">正在汇总公司经营大盘数据...</div>;

  const { kpis } = data;
  const firstForecastLabel = forecastPoints[0]?.axisLabel;
  const lastForecastLabel = forecastPoints[forecastPoints.length - 1]?.axisLabel;
  const totalForecast12w = forecastPoints.reduce((acc, x) => acc + (x.forecast || 0), 0);
  const totalCapacity12w = forecastPoints.reduce((acc, x) => acc + (x.capacity || 0), 0);
  const gapWeeks = forecastPoints.filter((t) => t.isOverCap);
  const peakFactory = [...data.factory_loads].sort((a, b) => b.load_pct - a.load_pct)[0];
  const highRisks = data.risks.filter((r) => r.level === '高');

  // 自动拆分给老板看的「经营亮点/成绩」与「需定方向的关键问题」
  const highlights = [
    `车间计划达成率 ${kpis.plan_achieve_pct}%，实际产出执行稳健`,
    `AI 预测准度 ${kpis.backtest_accuracy_pct}%（较传统人工基准提升 +${kpis.fva_pt}%）`,
    gapWeeks.length === 0
      ? '未来 12 周产能总体充裕，无结构性爆载'
      : `当前已锁定「${meta?.enterprise.active_sop_scene || 'S1 加班扩能'}」应对 ${gapWeeks.length} 个旺季高峰周`,
  ];
  const executiveIssues = [
    kpis.shortage_work_orders > 0
      ? `供应链缺料预警：${kpis.shortage_work_orders} 张工单缺料（涉及 ${kpis.shortage_materials} 种紧缺料），需确认加急锁料方向`
      : '物料齐套状态健康，无停线风险',
    kpis.low_inventory_skus > 0
      ? `成品断货风险：${kpis.low_inventory_skus} 款商品库存不足 1 周（全司平均覆盖 ${kpis.inventory_coverage_days} 天），需优先保供`
      : `成品库存覆盖 ${kpis.inventory_coverage_days} 天，周转健康`,
    peakFactory
      ? `产能重心：${peakFactory.factory_name} 当前负荷 ${peakFactory.load_pct}%（全司订单准时率 ${kpis.aps_otd_pct}%）`
      : `全司订单准时率 ${kpis.aps_otd_pct}%`,
  ];

  return (
    <div>
      {/* 1. 高管顶部标题 */}
      <div className="page-head">
        <div>
          <h1 style={{ display: 'flex', alignItems: 'center' }}>
            公司经营与产销总览
            <InfoTip
              title="经营总览驾驶舱"
              text={`${meta?.enterprise.enterprise_name || '全公司'}全局经营大盘、重大风险与战略方向建议，想深入了解任意细节可直接向 AI 助手追问。`}
            />
          </h1>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn btn-soft" onClick={() => setSandboxOpen(true)}>
            经营推演分支
          </button>
          <button className="btn btn-soft" onClick={() => setBriefingOpen(true)}>
            本周产销会简报
          </button>
          <button
            className="btn btn-primary"
            onClick={() =>
              askAiWith('请从总经理视角给我做一份今日经营简报：全公司最大的成绩、最大的风险是什么，接下来管理层最该定哪几个方向？')
            }
          >
            <SparklesIcon size={14} /> 经营简报分析
          </button>
        </div>
      </div>

      <ExecutiveSandboxModal open={sandboxOpen} onClose={() => setSandboxOpen(false)} />
      <SopBriefingModal open={briefingOpen} onClose={() => setBriefingOpen(false)} />
      <WhiteBoxDrawer open={!!explainTarget} target={explainTarget} onClose={() => setExplainTarget(null)} />

      {/* 2. AI 经营总评：一分为二「成绩亮点」vs「需定方向问题」+ 老板快捷追问 AI */}
      <div
        className="card"
        style={{
          marginBottom: 16,
          borderColor: '#bfdbfe',
          background: 'linear-gradient(135deg, #f8fbff 0%, #ffffff 65%, #f5f3ff 100%)',
          padding: '14px 18px',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, flexWrap: 'wrap', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span className="pill pill-brand">经营摘要</span>
            <span style={{ fontSize: 12.5, color: 'var(--ink)', fontWeight: 600 }}>
              未来 12 周预计总需求 {fmtNum(totalForecast12w, 0)} 件 · 当前策略：{meta?.enterprise.active_sop_scene || 'S1 加班扩能'}
            </span>
          </div>
          <span className={`pill ${highRisks.length > 0 ? 'pill-warn' : 'pill-ok'}`}>
            高优先级关注 {highRisks.length} 项
          </span>
        </div>

        <div className="grid-12" style={{ gap: 12 }}>
          <div className="col-6" style={{ background: '#f0fdf4', border: '1px solid #bbf7d0', borderRadius: 9, padding: '10px 12px' }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: '#166534', marginBottom: 5 }}>✓ 经营成绩与正向亮点</div>
            <ul style={{ margin: 0, paddingLeft: 16, fontSize: 12.5, color: '#14532d', lineHeight: 1.7 }}>
              {highlights.map((h) => (
                <li key={h}>{h}</li>
              ))}
            </ul>
          </div>
          <div className="col-6" style={{ background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 9, padding: '10px 12px' }}>
            <div style={{ fontSize: 12, fontWeight: 700, color: '#92400e', marginBottom: 5 }}>⚠ 需管理层关注与定方向的问题</div>
            <ul style={{ margin: 0, paddingLeft: 16, fontSize: 12.5, color: '#78350f', lineHeight: 1.7 }}>
              {executiveIssues.map((it) => (
                <li key={it}>{it}</li>
              ))}
            </ul>
          </div>
        </div>

        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--line-soft)' }}>
          <span style={{ fontSize: 11.5, color: 'var(--faint)' }}>快捷追问：</span>
          {[
            '本月和下月最大的产能缺口在哪里？加班还是外协更划算？',
            '哪些明星单品快断货了？缺料影响了哪些交付？',
            '最近预测准度和车间计划达成率表现如何？核心瓶颈是什么？',
          ].map((q) => (
            <button key={q} className="btn btn-sm btn-soft" style={{ fontSize: 11.5 }} onClick={() => askAiWith(q)}>
              {q}
            </button>
          ))}
        </div>
      </div>

      {/* 3. 六大公司经营大盘 KPI（纯净高管视角，公式与口径收入悬浮提示） */}
      <div className="kpi-grid-6" style={{ marginBottom: 16 }}>
        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              需求预测准度
              <InfoTip text={`基于历史留出回测测算（误差率 ${kpis.backtest_wape_pct}%），较传统基线提准 +${kpis.fva_pt}%。`} />
            </span>
            <span className="pill pill-ok" style={{ fontSize: 10 }}>AI +{kpis.fva_pt}%</span>
          </div>
          <div className="kpi-value">{kpis.backtest_accuracy_pct}%</div>
          <div className="kpi-meta">未来 12 周 {fmtNum(totalForecast12w, 0)} 件</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              车间计划达成率
              <InfoTip text="按上周车间实际产出与计划产量之比汇总统计。" />
            </span>
          </div>
          <div className="kpi-value">{kpis.plan_achieve_pct}%</div>
          <div className="kpi-meta">近期实际执行表现</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              订单交付准时率
              <InfoTip text="按当前生效车间排程的预计完工时间与承诺交期核对得出。" />
            </span>
          </div>
          <div className="kpi-value" style={{ color: kpis.aps_otd_pct >= 85 ? 'var(--ok)' : 'var(--warn)' }}>
            {kpis.aps_otd_pct}%
          </div>
          <div className="kpi-meta">生效排程交付评估</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              全厂产能负荷
              <InfoTip text={`已排产工时 ${kpis.aps_scheduled_hours}h，总可用工时 ${kpis.aps_available_hours}h。`} />
            </span>
          </div>
          <div className="kpi-value" style={{ color: kpis.aps_load_pct > 95 ? 'var(--risk)' : 'var(--ink)' }}>
            {kpis.aps_load_pct}%
          </div>
          <div className="kpi-meta">{kpis.aps_scheduled_hours}h / {kpis.aps_available_hours}h</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              成品库存覆盖
              <InfoTip text="按现有成品库存除以未来周均预测销量折算的可售天数。" />
            </span>
          </div>
          <div className="kpi-value">{kpis.inventory_coverage_days} 天</div>
          <div className="kpi-meta">不足 1 周：{kpis.low_inventory_skus} 款商品</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              缺料待排工单
              <InfoTip text="物料未齐套的工单将被自动拦截在主排程之外，防止车间开机待料。" />
            </span>
          </div>
          <div className="kpi-value" style={{ color: kpis.shortage_work_orders > 0 ? 'var(--risk)' : 'var(--ok)' }}>
            {kpis.shortage_work_orders} 单
          </div>
          <div className="kpi-meta">紧缺物料 {kpis.shortage_materials} 种</div>
        </div>
      </div>

      {/* 4. 主大盘区：左公司产销大盘走势 + 右高优先级经营问题 */}
      <div className="grid-12">
        <div className="card col-8">
          <div className="card-head" style={{ alignItems: 'center' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                公司需求与产能走势
                <InfoTip
                  title="图表口径说明"
                  text={
                    granularity === 'month'
                      ? `按标准自然月日历天数折算汇总（件/月），消除大小月与5周一月失真。左深灰曲线为历史实绩，右紫线为${currentHorizonLabel}预测，红点表示超有效产能缺口。`
                      : granularity === 'year'
                        ? '按年度总口径对比近一年实际出货与未来一年预测总量。'
                        : `按周统计总量（件/周），自动匹配均衡历史窗口对比${currentHorizonLabel}预测，红点代表周度产能缺口。`
                  }
                />
              </h3>
              {gapWeeks.length > 0 && (
                <span className="pill pill-risk">
                  {gapWeeks.length} 个缺口{periodUnit}
                </span>
              )}
              <WhyButton
                label="看预测依据"
                onClick={() => setExplainTarget({ kind: 'forecast', version: version || undefined, factory })}
              />
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
              <select
                className="ctx-select"
                style={{ height: 28, fontSize: 12, padding: '0 8px' }}
                value={granularity}
                title="选择时间周期颗粒度"
                onChange={(e) => {
                  const next = e.target.value as TimeGranularity;
                  setGranularity(next);
                  setHorizonWeeks(defaultHorizonForGranularity(next));
                }}
              >
                {(['month', 'week', 'year'] as TimeGranularity[]).map((g) => (
                  <option key={g} value={g}>
                    {GRANULARITY_LABELS[g]}
                  </option>
                ))}
              </select>
              <select
                className="ctx-select"
                style={{ height: 28, fontSize: 12, padding: '0 8px' }}
                value={horizonWeeks}
                title="选择预测展望长度"
                onChange={(e) => setHorizonWeeks(Number(e.target.value))}
              >
                {horizonOptions.map((opt) => (
                  <option key={opt.weeks} value={opt.weeks}>
                    {opt.label}
                  </option>
                ))}
              </select>
              <div className="seg-group" title="切换图表/明细表">
                <button className={`seg-btn ${chartView === 'chart' ? 'active' : ''}`} onClick={() => setChartView('chart')}>
                  图
                </button>
                <button className={`seg-btn ${chartView === 'table' ? 'active' : ''}`} onClick={() => setChartView('table')}>
                  表
                </button>
              </div>
              {chartView === 'chart' && (
                <button
                  className={`btn btn-sm ${showBaseline ? 'btn-soft' : ''}`}
                  style={{ height: 28 }}
                  onClick={() => setShowBaseline((v) => !v)}
                  title="叠加不含促销/人工事件的纯算法基线"
                >
                  基线
                </button>
              )}
            </div>
          </div>

          {chartView !== 'table' ? (
            <>
              <ChartLegendBar
                unitNote={`件 / ${periodUnit}`}
                items={[
                  { label: `历史实绩`, color: '#475569', kind: granularity === 'year' ? 'bar' : 'line' },
                  { label: `${currentHorizonLabel}预测`, color: '#7c3aed', kind: granularity === 'year' ? 'bar' : 'line' },
                  ...(granularity !== 'year' ? [{ label: `超产能缺口`, color: '#dc2626', kind: 'dot' as const }] : []),
                  { label: '有效产能上限', color: '#059669', kind: 'dashed' as const },
                  ...(showBaseline ? [{ label: '算法基线', color: '#2563eb', kind: 'dashed' as const }] : []),
                ]}
              />
              <div style={{ height: 300 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={visibleChartPoints} margin={{ top: 24, right: 18, left: 6, bottom: 8 }}>
                    <defs>
                      <linearGradient id="cockpitHistGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#64748b" stopOpacity={0.2} />
                        <stop offset="100%" stopColor="#64748b" stopOpacity={0.02} />
                      </linearGradient>
                      <linearGradient id="cockpitFcGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#8b5cf6" stopOpacity={0.16} />
                        <stop offset="100%" stopColor="#8b5cf6" stopOpacity={0.01} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                    {granularity !== 'year' && firstForecastLabel && lastForecastLabel && (
                      <ReferenceArea
                        x1={firstForecastLabel}
                        x2={lastForecastLabel}
                        fill="#f5f3ff"
                        fillOpacity={0.5}
                        ifOverflow="extendDomain"
                      />
                    )}
                    <XAxis
                      dataKey="axisLabel"
                      interval={granularity === 'year' ? 0 : 'preserveStartEnd'}
                      minTickGap={granularity === 'week' ? 22 : 16}
                      tick={{ fontSize: 11, fill: '#475569' }}
                      tickLine={false}
                      axisLine={{ stroke: '#cbd5e1' }}
                    />
                    <YAxis
                      domain={[0, (m: number) => niceAxisUpper(m)]}
                      tick={{ fontSize: 11, fill: '#475569' }}
                      tickFormatter={(v: number) => formatQtyAxis(v)}
                      tickLine={false}
                      axisLine={false}
                      width={52}
                      label={{ value: `件/${periodUnit}`, position: 'top', offset: 10, fontSize: 11, fill: '#64748b' }}
                    />
                    <Tooltip
                      content={({ active, payload }) => {
                        if (!active || !payload || !payload.length) return null;
                        const pt = payload[0]?.payload as BalancedChartPoint | undefined;
                        if (!pt) return null;
                        const isFc = pt.phase === 'forecast';
                        const rows = isFc
                          ? [
                              { label: '最终预测总量', value: `${fmtNum(pt.forecast || 0, 0)} 件`, color: pt.isOverCap ? '#dc2626' : '#7c3aed', bold: true },
                              ...(showBaseline && pt.baseline != null
                                ? [{ label: '算法基线总量', value: `${fmtNum(pt.baseline, 0)} 件`, color: '#2563eb' }]
                                : []),
                              ...(pt.capacity != null
                                ? [{ label: '全厂有效产能', value: `${fmtNum(pt.capacity, 0)} 件`, color: '#059669' }]
                                : []),
                            ]
                          : [{ label: '历史实际出货总量', value: `${fmtNum(pt.actual || 0, 0)} 件`, color: '#475569', bold: true }];
                        const footer = isFc
                          ? pt.isOverCap
                            ? `产能缺口 ${fmtNum(Math.abs(pt.gap || 0), 0)} 件（负荷 ${pt.loadPct ?? '—'}%）`
                            : `产能富余 +${fmtNum(pt.gap || 0, 0)} 件（负荷 ${pt.loadPct ?? '—'}%）`
                          : granularity === 'month'
                            ? '按完整自然月日历天数折算的实际出货量'
                            : granularity === 'year'
                              ? '近 52 周全年实际出货累计'
                              : '该周 7 天合计实际出货总量';
                        return (
                          <ChartTooltipCard
                            title={pt.rangeTitle}
                            badge={isFc ? '未来预测' : '历史实绩'}
                            badgeTone={isFc ? (pt.isOverCap ? 'risk' : 'forecast') : 'history'}
                            rows={rows}
                            footer={footer}
                            footerTone={isFc ? (pt.isOverCap ? 'risk' : 'ok') : 'neutral'}
                          />
                        );
                      }}
                    />
                    {granularity !== 'year' && firstForecastLabel && (
                      <ReferenceLine
                        x={firstForecastLabel}
                        stroke="#7c3aed"
                        strokeDasharray="4 4"
                        label={{ value: `${currentHorizonLabel} →`, position: 'insideTopLeft', dx: 6, fontSize: 11, fill: '#6d28d9', fontWeight: 600 }}
                      />
                    )}
                    {granularity === 'year' ? (
                      <>
                        <Bar isAnimationActive={false} dataKey="actual" name="近一年实绩" fill="#64748b" radius={[8, 8, 0, 0]} maxBarSize={76}>
                          <LabelList dataKey="actual" position="top" offset={8} formatter={(v: number) => (v != null ? formatCompactQty(v) : '')} style={{ fontSize: 12, fontWeight: 700, fill: '#334155' }} />
                        </Bar>
                        <Bar isAnimationActive={false} dataKey="forecast" name="未来一年预测" fill="#7c3aed" radius={[8, 8, 0, 0]} maxBarSize={76}>
                          <LabelList dataKey="forecast" position="top" offset={8} formatter={(v: number) => (v != null ? formatCompactQty(v) : '')} style={{ fontSize: 12, fontWeight: 700, fill: '#5b21b6' }} />
                        </Bar>
                        <Line isAnimationActive={false} type="monotone" dataKey="capacity" name="有效产能" stroke="#059669" strokeWidth={2.2} strokeDasharray="5 3" dot={{ r: 4, fill: '#059669' }} />
                      </>
                    ) : (
                      <>
                        <Area
                          isAnimationActive={false}
                          type="monotone"
                          dataKey="actual"
                          name="历史实际出货"
                          stroke="#475569"
                          strokeWidth={2.2}
                          fill="url(#cockpitHistGrad)"
                          dot={granularity === 'month' ? { r: 3, fill: '#475569', stroke: '#ffffff', strokeWidth: 1.2 } : false}
                          activeDot={{ r: 4.5, fill: '#334155', stroke: '#ffffff', strokeWidth: 1.5 }}
                        />
                        <Area
                          isAnimationActive={false}
                          type="monotone"
                          dataKey="forecastLine"
                          name="未来预测阴影"
                          stroke="none"
                          fill="url(#cockpitFcGrad)"
                          tooltipType="none"
                        />
                        {showBaseline && (
                          <Line
                            isAnimationActive={false}
                            type="monotone"
                            dataKey="baselineLine"
                            name="算法基线"
                            stroke="#2563eb"
                            strokeWidth={1.7}
                            strokeDasharray="5 4"
                            dot={false}
                          />
                        )}
                        <Line
                          isAnimationActive={false}
                          type="monotone"
                          dataKey="capacity"
                          name="有效产能"
                          stroke="#059669"
                          strokeWidth={1.9}
                          strokeDasharray="5 3"
                          dot={false}
                        />
                        <Line
                          isAnimationActive={false}
                          type="monotone"
                          dataKey="forecastLine"
                          name="未来预测"
                          stroke="#7c3aed"
                          strokeWidth={2.6}
                          dot={(props: { cx?: number; cy?: number; payload?: BalancedChartPoint; index?: number }) => {
                            if (props.cx == null || props.cy == null || props.payload?.phase !== 'forecast' || props.payload?.forecast == null) {
                              return <g key={`fc-empty-${props.index}`} />;
                            }
                            const over = Boolean(props.payload.isOverCap);
                            return (
                              <circle
                                key={`fc-dot-${props.index}`}
                                cx={props.cx}
                                cy={props.cy}
                                r={over ? 4.6 : 3.6}
                                fill={over ? '#dc2626' : '#7c3aed'}
                                stroke="#ffffff"
                                strokeWidth={1.6}
                              />
                            );
                          }}
                        />
                      </>
                    )}
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </>
          ) : (
            <div className="tbl-wrap" style={{ maxHeight: 356, overflowY: 'auto' }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>周期</th>
                    <th className="num">预测总量（件）</th>
                    <th className="num">算法基线（件）</th>
                    <th className="num">有效产能（件）</th>
                    <th className="num">供需盈缺（件）</th>
                    <th className="num">产能负荷</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {forecastPoints.map((w) => (
                    <tr key={w.key}>
                      <td className="tnum" style={{ fontWeight: 600 }}>{w.rangeTitle}</td>
                      <td className="num tnum" style={{ fontWeight: 700, color: '#4c1d95' }}>{fmtNum(w.forecast || 0, 0)}</td>
                      <td className="num tnum" style={{ color: 'var(--muted)' }}>{fmtNum(w.baseline || 0, 0)}</td>
                      <td className="num tnum">{w.capacity != null ? fmtNum(w.capacity, 0) : '—'}</td>
                      <td className="num tnum" style={{ fontWeight: 700, color: (w.gap || 0) < 0 ? 'var(--risk)' : 'var(--ok)' }}>
                        {w.gap != null ? ((w.gap || 0) >= 0 ? `+${fmtNum(w.gap, 0)}` : fmtNum(w.gap, 0)) : '—'}
                      </td>
                      <td className="num tnum">{w.loadPct != null ? `${w.loadPct}%` : '—'}</td>
                      <td>
                        <span className={`pill ${w.isOverCap ? 'pill-risk' : 'pill-ok'}`}>
                          {w.isOverCap ? '产能缺口' : '产能充足'}
                        </span>
                      </td>
                    </tr>
                  ))}
                  <tr style={{ background: '#f8fafc', fontWeight: 700 }}>
                    <td>{currentHorizonLabel}合计</td>
                    <td className="num tnum">{fmtNum(totalForecast12w, 0)}</td>
                    <td className="num tnum">{fmtNum(forecastPoints.reduce((s, x) => s + (x.baseline || 0), 0), 0)}</td>
                    <td className="num tnum">{fmtNum(totalCapacity12w, 0)}</td>
                    <td className="num tnum" style={{ color: totalCapacity12w - totalForecast12w < 0 ? 'var(--risk)' : 'var(--ok)' }}>
                      {totalCapacity12w - totalForecast12w >= 0
                        ? `+${fmtNum(totalCapacity12w - totalForecast12w, 0)}`
                        : fmtNum(totalCapacity12w - totalForecast12w, 0)}
                    </td>
                    <td className="num tnum">{totalCapacity12w > 0 ? `${Math.round((totalForecast12w / totalCapacity12w) * 1000) / 10}%` : '—'}</td>
                    <td>
                      <span className={`pill ${gapWeeks.length > 0 ? 'pill-warn' : 'pill-ok'}`}>
                        {gapWeeks.length} 个缺口周
                      </span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* 高优先级经营问题（只读洞察 + 问 AI 详述，绝不让老板自己去修单） */}
        <div className="card col-4">
          <div className="card-head">
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
              高优先级经营问题
              <InfoTip text="聚焦影响交付、库存与成本的核心异常，点击卡片下方可追问 AI 原因与对策。" />
            </h3>
          </div>
          <div className="list-stack">
            {data.risks.map((r, i) => (
              <div
                key={i}
                className="list-item"
                style={{ alignItems: 'flex-start', flexDirection: 'column', gap: 6, padding: '10px 12px' }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%', gap: 8 }}>
                  <strong style={{ color: 'var(--ink)', fontSize: 13 }}>{r.title}</strong>
                  <span className={`pill ${r.level === '高' ? 'pill-risk' : r.level === '中' ? 'pill-warn' : 'pill-ok'}`}>
                    {r.level}风险
                  </span>
                </div>
                <div style={{ fontSize: 12, color: 'var(--muted)', lineHeight: 1.5 }}>{r.detail}</div>
                <button
                  className="btn btn-sm btn-soft"
                  style={{ fontSize: 11, padding: '3px 9px' }}
                  onClick={() => askAiWith(`针对经营风险「${r.title}（${r.detail}）」，请帮我深入分析根本原因并给出 2 个可选管理层应对方向`)}
                >
                  深入分析
                </button>
              </div>
            ))}
          </div>
        </div>

        {/* 5. 主线多方案选择区：无唯一标准答案，展示 3 套实算方案供自主选择，并支持一键回滚与进入推演分支 */}
        <div className="col-12">
          <DecisionOptionsPanel
            onExplainSchedule={() => setExplainTarget({ kind: 'schedule', factory })}
            onOpenSandbox={() => setSandboxOpen(true)}
          />
        </div>

        {/* 6. 底部产能态势（产线热力图按需展开，点击产线即可看白盒负荷归因） */}
        <div className="card col-12">
          <div className="card-head">
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
              各工厂产能负荷态势
              <InfoTip text="工厂级宏观产能利用率；点击右侧按钮可按需展开各条产线未来 4 周负荷热力明细，点击产线名称可查看负荷归因。" />
            </h3>
            <button className="btn btn-sm" onClick={() => setShowLineHeatmap((v) => !v)}>
              {showLineHeatmap ? '收起产线明细' : '展开产线 4 周明细'}
            </button>
          </div>
          <div style={{ marginBottom: showLineHeatmap ? 14 : 4 }}>
            {data.factory_loads.map((fl) => (
              <div key={fl.factory_code} className="bar-row">
                <span className="bar-label">{fl.factory_name}</span>
                <div className="bar-track">
                  <div
                    className="bar-fill"
                    style={{
                      width: `${Math.min(100, fl.load_pct)}%`,
                      background: fl.load_pct > 95 ? 'var(--risk)' : fl.load_pct > 85 ? 'var(--warn)' : 'var(--ok)',
                    }}
                  />
                </div>
                <span className="bar-val">{fl.load_pct}%</span>
              </div>
            ))}
          </div>
          {showLineHeatmap && (
            <div className="heat-grid">
              <div style={{ color: 'var(--muted)', fontSize: 11.5, fontWeight: 600 }}>产线 / 周次</div>
              {data.heatmap_weeks.map((wk) => (
                <div key={wk} style={{ textAlign: 'center', color: 'var(--muted)', fontSize: 11.5, fontWeight: 600 }}>
                  {wk}
                </div>
              ))}
              {data.heatmap.map((row) => (
                <div key={row.line_code} style={{ display: 'contents' }}>
                  <button
                    type="button"
                    onClick={() => setExplainTarget({ kind: 'schedule', lineCode: row.line_code, factory })}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 4,
                      fontWeight: 600,
                      color: '#2563eb',
                      background: 'transparent',
                      border: 'none',
                      cursor: 'pointer',
                      padding: 0,
                      textAlign: 'left',
                    }}
                    title="点击查看该产线负荷与工单白盒归因"
                  >
                    {row.line_name}
                  </button>
                  {row.cells.map((c) => (
                    <div key={c.week} className={`heat-cell ${heatClass(c.load_pct)}`}>
                      {c.load_pct}%
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
