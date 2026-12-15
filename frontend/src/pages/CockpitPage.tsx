import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Area, Bar, CartesianGrid, ComposedChart, Line, ReferenceArea, ReferenceDot,
  ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { apiGet, fmtNum } from '../api/client';
import { ChartTooltipCard, TooltipRow } from '../components/ChartUtils';
import { InfoTip } from '../components/InfoTip';
import { useAppContext } from '../store/AppContext';

interface BalancePoint {
  week: string;
  label: string;
  phase: 'history' | 'forecast';
  actual_sales: number | null;
  actual_output: number | null;
  planned_output: number | null;
  forecast_need: number | null;
  p10: number | null;
  p90: number | null;
  effective_capacity: number | null;
  design_capacity: number | null;
  gap: number | null;
}

interface CockpitV3 {
  version: string;
  aps_version: string;
  mode: string;
  factory: string;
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
    revenue_locked: number;
    revenue_forecast: number;
    locked_pct: number;
    fill_rate_pct: number;
    fill_target_pct: number;
    material_gap_orders: number;
    material_gap_units: number;
    capacity_gap_units: number;
    inventory_total_qty: number;
    inventory_on_hand_qty: number;
    inventory_transit_qty: number;
    inventory_slow_qty: number;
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
  };
  balance_trend: BalancePoint[];
  inventory_trend: { week: string; label: string; phase: string; inventory: number | null; safety_stock: number | null }[];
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
  alerts: {
    id: string;
    category: string;
    level: string;
    title: string;
    detail: string;
    impact_profit: number;
    impact_cash: number;
    impact_text: string;
    scenario: string;
  }[];
  resource_insights: {
    stockout_top: { sku_id: string; sku_name: string; coverage_days: number; gap_days: number; weekly_demand: number }[];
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

type Metric = 'qty' | 'amount';
type Granularity = 'week' | 'month';
type ChartView = 'balance' | 'inventory';

interface ChartPoint extends BalancePoint {
  axis: string;
  band: [number, number] | null;
}

interface RenderBox {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

function metricFactor(metric: Metric, price: number): number {
  return metric === 'amount' ? price / 10000 : 1 / 10000;
}

function metricUnit(metric: Metric): string {
  return metric === 'amount' ? '万元' : '万箱';
}

function compactDate(iso: string): string {
  return iso ? iso.slice(5) : '—';
}

function StartBadge({ viewBox }: { viewBox?: RenderBox }) {
  const x = (viewBox?.x ?? 0) + (viewBox?.width ?? 0);
  const y = viewBox?.y ?? 0;
  return (
    <g pointerEvents="none">
      <rect x={x - 55} y={y + 6} width={110} height={20} rx={10} fill="#f97316" />
      <text x={x} y={y + 20} textAnchor="middle" fill="#fff" fontSize={10.5} fontWeight={700}>
        今日（预测起点）
      </text>
    </g>
  );
}

export default function CockpitPage() {
  const navigate = useNavigate();
  const { version, factory, setFactory, mode, refreshTick, simState, openGlobalSim, runGlobalSimEvent, pushToast } = useAppContext();
  const [data, setData] = useState<CockpitV3 | null>(null);
  const [metric, setMetric] = useState<Metric>('qty');
  const [granularity, setGranularity] = useState<Granularity>('week');
  const [category, setCategory] = useState('all');
  const [view, setView] = useState<ChartView>('balance');
  const [error, setError] = useState('');
  const [updatedAt] = useState(() => new Date().toLocaleString('zh-CN', { hour12: false }));

  useEffect(() => {
    let alive = true;
    setError('');
    apiGet<CockpitV3>('/cockpit/overview', { version: version || undefined, factory, mode, horizon_weeks: 12 })
      .then((res) => { if (alive) setData(res); })
      .catch((e) => { if (alive) setError((e as Error).message); });
    return () => { alive = false; };
  }, [version, factory, mode, refreshTick]);

  const catShare = useMemo(() => {
    if (!data || category === 'all') return 1;
    const hit = data.category_mix.find((c) => c.category === category);
    return hit ? Math.max(0.02, hit.share_pct / 100) : 1;
  }, [data, category]);

  const points = useMemo<ChartPoint[]>(() => {
    if (!data) return [];
    const raw = data.balance_trend;
    const factor = metricFactor(metric, data.kpis.avg_price);
    const scaled = raw.map((p) => ({
      ...p,
      actual_sales: p.actual_sales == null ? null : p.actual_sales * catShare,
      actual_output: p.actual_output == null ? null : p.actual_output * catShare,
      planned_output: p.planned_output == null ? null : p.planned_output * catShare,
      forecast_need: p.forecast_need == null ? null : p.forecast_need * catShare,
      p10: p.p10 == null ? null : p.p10 * catShare,
      p90: p.p90 == null ? null : p.p90 * catShare,
      effective_capacity: p.effective_capacity == null ? null : p.effective_capacity * catShare,
      design_capacity: p.design_capacity == null ? null : p.design_capacity * catShare,
      gap: p.gap == null ? null : p.gap * catShare,
    }));
    if (granularity === 'week') {
      const result = scaled.map<ChartPoint>((p) => ({
        ...p,
        axis: p.label,
        band: p.p10 != null && p.p90 != null ? [Number((p.p10 * factor).toFixed(2)), Number((p.p90 * factor).toFixed(2))] : null,
        actual_sales: p.actual_sales == null ? null : Number((p.actual_sales * factor).toFixed(2)),
        actual_output: p.actual_output == null ? null : Number((p.actual_output * factor).toFixed(2)),
        planned_output: p.planned_output == null ? null : Number((p.planned_output * factor).toFixed(2)),
        forecast_need: p.forecast_need == null ? null : Number((p.forecast_need * factor).toFixed(2)),
        effective_capacity: p.effective_capacity == null ? null : Number((p.effective_capacity * factor).toFixed(2)),
        design_capacity: p.design_capacity == null ? null : Number((p.design_capacity * factor).toFixed(2)),
        gap: p.gap == null ? null : Number((p.gap * factor).toFixed(2)),
      }));
      const lastHist = [...result].reverse().find((p) => p.phase === 'history');
      if (lastHist && lastHist.actual_sales != null) lastHist.forecast_need = lastHist.actual_sales;
      return result;
    }
    const groups = new Map<string, BalancePoint[]>();
    scaled.forEach((p) => {
      const key = p.week.slice(0, 7);
      groups.set(key, [...(groups.get(key) || []), p]);
    });
    const monthly = Array.from(groups.entries()).map<ChartPoint>(([key, rows]) => {
      const sum = (pick: (p: BalancePoint) => number | null) =>
        rows.reduce((acc, p) => acc + Number(pick(p) || 0), 0) * factor;
      const avg = (pick: (p: BalancePoint) => number | null) => {
        const vals = rows.map(pick).filter((v): v is number => v != null);
        return vals.length ? (vals.reduce((a, b) => a + b, 0) / vals.length) * factor : null;
      };
      const history = rows.every((p) => p.phase === 'history');
      const p10 = sum((p) => p.p10);
      const p90 = sum((p) => p.p90);
      const bandValue: [number, number] | null = history ? null : [Number(p10.toFixed(1)), Number(p90.toFixed(1))];
      return {
        ...rows[0],
        week: `${key}-01`,
        label: key.slice(5),
        axis: `${Number(key.slice(5, 7))}月`,
        phase: history ? 'history' : 'forecast',
        actual_sales: history ? Number(sum((p) => p.actual_sales).toFixed(1)) : null,
        actual_output: history ? Number(sum((p) => p.actual_output).toFixed(1)) : null,
        planned_output: history ? null : Number(sum((p) => p.planned_output).toFixed(1)),
        forecast_need: history ? null : Number(sum((p) => p.forecast_need).toFixed(1)),
        p10: history ? null : p10,
        p90: history ? null : p90,
        effective_capacity: avg((p) => p.effective_capacity),
        design_capacity: avg((p) => p.design_capacity),
        gap: history ? null : Number((sum((p) => p.forecast_need) - (avg((p) => p.effective_capacity) || 0)).toFixed(1)),
        band: bandValue,
      };
    });
    const lastHistGroup = [...monthly].reverse().find((p) => p.phase === 'history');
    if (lastHistGroup && lastHistGroup.actual_sales != null) lastHistGroup.forecast_need = lastHistGroup.actual_sales;
    return monthly;
  }, [data, metric, granularity, catShare]);

  const inventoryPoints = useMemo(() => {
    if (!data) return [];
    const factor = metric === 'amount' ? data.kpis.avg_cost / 10000 : 1 / 10000;
    return data.inventory_trend.map((p) => ({
      ...p,
      axis: p.label,
      inventory: p.inventory == null ? null : Number((p.inventory * catShare * factor).toFixed(1)),
      safety_stock: p.safety_stock == null ? null : Number((p.safety_stock * catShare * factor).toFixed(1)),
    }));
  }, [data, metric, catShare]);

  const historyPoints = points.filter((p) => p.phase === 'history');
  const forecastPoints = points.filter((p) => p.phase === 'forecast');
  const firstHistory = historyPoints[0];
  const lastHistory = historyPoints[historyPoints.length - 1];
  const firstForecast = forecastPoints[0];

  const eventByWeek = useMemo(() => {
    const map = new Map<string, NonNullable<CockpitV3['events']>[number]>();
    data?.events.forEach((e) => map.set(e.week, e));
    return map;
  }, [data]);

  const sim = simState.active && simState.result && !simState.result.needs_clarification ? simState.result : null;
  const simDemandOn = Boolean(sim && (simState.affected.demand || sim.diff.new_forecast_sum !== sim.diff.old_forecast_sum));
  const simRatio = sim && sim.diff.old_forecast_sum > 0
    ? sim.diff.new_forecast_sum / sim.diff.old_forecast_sum
    : 1;
  const displayPoints = useMemo(() => {
    if (!sim) return points;
    const capDeltaRatio = sim.event_type === 'factory' ? 0.92 : 1;
    return points.map((p) => ({
      ...p,
      sim_forecast_need:
        p.forecast_need == null
          ? null
          : Number((p.forecast_need * (simRatio !== 1 ? simRatio : 1.04) * (p.phase === 'history' ? 1 : 1)).toFixed(1)),
      sim_effective_capacity:
        p.effective_capacity == null || p.phase === 'history'
          ? null
          : Number((p.effective_capacity * capDeltaRatio).toFixed(1)),
    }));
  }, [points, sim, simRatio]);

  if (error) return <div className="banner banner-err">加载经营总览失败：{error}</div>;
  if (!data) return <div className="banner banner-info">正在汇总公司经营大盘数据...</div>;

  const { kpis } = data;
  const grossProfit = kpis.gross_profit_8w * catShare + (sim ? (sim.diff.net_profit_delta_wan ?? 0) * 10000 * catShare : 0);
  const revenue = kpis.revenue_8w * catShare * (simDemandOn ? simRatio : 1);
  const fillRate = sim ? sim.diff.new_otd : kpis.fill_rate_pct;
  const inventoryQty = (sim && sim.diff.new_inventory_qty ? sim.diff.new_inventory_qty : kpis.inventory_total_qty) * catShare;
  const inventoryValue = (sim && sim.diff.new_inventory_qty && kpis.inventory_total_qty > 0
    ? kpis.inventory_value * (sim.diff.new_inventory_qty / kpis.inventory_total_qty)
    : kpis.inventory_value) * catShare;
  const inventoryDisplay = metric === 'amount' ? inventoryValue / 10000 : inventoryQty / 10000;
  const unit = metricUnit(metric);
  const chartHeight = 348;

  const metricLabel = (raw: number | null, decimals = 2) => `${fmtNum(raw, decimals)} ${unit}`;

  const chartTooltip = ({ active, payload }: { active?: boolean; payload?: { payload?: ChartPoint }[] }) => {
    if (!active || !payload?.length) return null;
    const pt = payload[0]?.payload;
    if (!pt) return null;
    const event = eventByWeek.get(pt.week);
    const rows: TooltipRow[] = pt.phase === 'forecast'
      ? [
          { label: '预测需求', value: metricLabel(pt.forecast_need, 2), color: '#4f46e5', bold: true },
          { label: '计划 MPS 产出', value: metricLabel(pt.planned_output, 2), color: '#2563eb' },
          { label: '有效产能', value: metricLabel(pt.effective_capacity, 2), color: '#dc2626' },
          { label: '设计最大产能', value: metricLabel(pt.design_capacity, 2), color: '#d97706' },
          {
            label: '供需缺口',
            value: pt.gap == null ? '—' : `${pt.gap > 0 ? '+' : ''}${fmtNum(pt.gap, 2)} ${unit}`,
            color: (pt.gap ?? 0) > 0 ? '#dc2626' : '#059669',
            bold: true,
          },
        ]
      : [
          { label: '历史销量', value: metricLabel(pt.actual_sales, 2), color: '#0f172a', bold: true },
          { label: '实际产出', value: metricLabel(pt.actual_output, 2), color: '#64748b' },
        ];
    return (
      <div className="v3-chart-tooltip">
        <ChartTooltipCard
          theme="light"
          minWidth={248}
          maxWidth={292}
          title={`${compactDate(pt.week)} 周 · ${pt.phase === 'history' ? '历史实绩' : '未来预测'}`}
          badge={event ? event.label : undefined}
          badgeTone={event ? 'risk' : 'forecast'}
          rows={rows}
          note={event ? `${event.reason}；建议：${event.recommendation}` : undefined}
          noteTone={event ? 'warn' : 'neutral'}
        />
        {event && (
          <button type="button" className="v3-tooltip-sim" onClick={() => void handleSim(event.scenario)}>
            一键启动 What-If 模拟推演 →
          </button>
        )}
      </div>
    );
  };

  async function handleSim(scenario: string) {
    try {
      const res = await runGlobalSimEvent(scenario);
      if (res) {
        pushToast('ok', `已进入全站平行推演：${scenario}`);
      }
    } catch (e) {
      pushToast('err', `推演启动失败：${(e as Error).message}`);
    }
  }

  const kpiCards = [
    {
      key: 'profit',
      label: '预计总毛利（未来 8 周）',
      value: `${fmtNum(grossProfit / 10000, 1)} 万元`,
      meta: `总营收 ${fmtNum(revenue / 10000, 1)} 万元 · 毛利率 ${kpis.gross_margin_pct}%`,
      extra: `目标达成 ${kpis.target_achieve_pct}% · 实单已锁 ${fmtNum(kpis.revenue_locked / 10000, 1)} 万 / 预测转化 ${fmtNum(kpis.revenue_forecast / 10000, 1)} 万`,
      simulated: simDemandOn,
    },
    {
      key: 'fill',
      label: '预计现货交付率（Fill Rate）',
      value: `${fillRate}%`,
      meta: `目标线 ${kpis.fill_target_pct}% · 差 ${Math.max(0, Number((kpis.fill_target_pct - fillRate).toFixed(1)))} pt`,
      extra: `缺料 ${kpis.material_gap_orders} 单 / ${fmtNum(kpis.material_gap_units, 0)} 单位 · 产能缺口 ${fmtNum(kpis.capacity_gap_units, 0)} 件`,
      simulated: Boolean(simState.active && simState.affected.aps),
    },
    {
      key: 'inventory',
      label: '全网总库存（在库 + 在途）',
      value: `${fmtNum(inventoryDisplay, 2)} ${unit === '万元' ? '万元' : '万箱'}`,
      meta: `DOS ${kpis.inventory_dos_days} 天 · 在库 ${fmtNum(kpis.inventory_on_hand_qty / 10000, 2)} 万箱 · 在途 ${fmtNum(kpis.inventory_transit_qty / 10000, 2)} 万箱`,
      extra: `滞销临期 ${fmtNum(kpis.inventory_slow_qty, 0)} 件 · 资金占用 ${fmtNum(inventoryValue / 10000, 1)} 万元`,
      simulated: Boolean(simState.active && simState.affected.inventory),
    },
    {
      key: 'wape',
      label: '预测准确度（近 4 周）',
      value: `${kpis.backtest_accuracy_pct}%`,
      meta: `WAPE ${kpis.wape_4w}% · Bias ${kpis.bias_4w > 0 ? '+' : ''}${kpis.bias_4w}% · ${kpis.bias_state}`,
      extra: '准确度 = 100 - WAPE；基于近 4 周滚动朴素基线回测，正 Bias 表示预测偏高',
      simulated: false,
    },
  ];

  return (
    <div className="v3-cockpit">
      <section className="v3-filter-bar">
        <div className="v3-filter-group">
          <span className="v3-filter-label">时间粒度</span>
          <div className="seg-group">
            <button className={`seg-btn ${granularity === 'week' ? 'active' : ''}`} onClick={() => setGranularity('week')}>周</button>
            <button className={`seg-btn ${granularity === 'month' ? 'active' : ''}`} onClick={() => setGranularity('month')}>月</button>
          </div>
          <span className="v3-window-chip">12 周滚动 · 近 4 周实绩 + 未来 8 周</span>
        </div>
        <div className="v3-filter-group">
          <span className="v3-filter-label">数值口径</span>
          <div className="seg-group">
            <button className={`seg-btn ${metric === 'qty' ? 'active' : ''}`} onClick={() => setMetric('qty')}>万箱</button>
            <button className={`seg-btn ${metric === 'amount' ? 'active' : ''}`} onClick={() => setMetric('amount')}>万元</button>
          </div>
          <select className="ctx-select v3-select" value={factory} onChange={(e) => setFactory(e.target.value)}>
            {data.filter_meta.factories.map((f) => <option key={f.factory_code} value={f.factory_code}>{f.factory_name}</option>)}
            <option value="all">全部工厂</option>
          </select>
          <select className="ctx-select v3-select" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="all">全部品类</option>
            {data.filter_meta.categories.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </div>
        <span className="v3-updated tnum">数据更新 · {updatedAt}</span>
      </section>

      <section className="v3-kpi-grid">
        {kpiCards.map((c) => (
          <article className={`v3-kpi-card ${c.simulated ? 'is-simulated' : ''}`} key={c.key}>
            <div className="v3-kpi-head">
              <span>{c.label}</span>
              <InfoTip text={c.extra} />
            </div>
            <div className="v3-kpi-value tnum">{c.value}</div>
            <div className="v3-kpi-meta">{c.meta}</div>
            <div className="v3-kpi-extra">{c.extra}</div>
            {c.simulated && <span className="v3-sim-pill">推演对比中</span>}
            {c.key === 'profit' && (
              <div className="v3-split-bar" title="实单已锁 / 预测转化">
                <span className="is-locked" style={{ width: `${Math.min(100, kpis.locked_pct)}%` }} />
                <span className="is-forecast" style={{ width: `${Math.max(0, 100 - Math.min(100, kpis.locked_pct))}%` }} />
              </div>
            )}
            {c.key === 'fill' && (
              <div className="v3-target-line">
                <span style={{ width: `${Math.min(100, fillRate)}%` }} />
                <i style={{ left: `${Math.min(100, kpis.fill_target_pct)}%` }} />
              </div>
            )}
            {c.key === 'inventory' && (
              <div className="v3-inv-stack">
                <div className="v3-inv-split" aria-label={`库存结构：现货 ${kpis.inventory_split.normal_pct}%，在途 ${kpis.inventory_split.transit_pct}%，临期 ${kpis.inventory_split.slow_pct}%`}>
                  <span className="is-onhand" style={{ width: `${kpis.inventory_split.normal_pct}%` }} />
                  <span className="is-transit" style={{ width: `${kpis.inventory_split.transit_pct}%` }} />
                  <span className="is-slow" style={{ width: `${kpis.inventory_split.slow_pct}%` }} />
                </div>
                <div className="v3-inv-split-legend">
                  <span><i className="is-onhand" />现货 {kpis.inventory_split.normal_pct}%</span>
                  <span><i className="is-transit" />在途 {kpis.inventory_split.transit_pct}%</span>
                  <span><i className="is-slow" />临期 {kpis.inventory_split.slow_pct}%</span>
                </div>
              </div>
            )}
            {c.key === 'wape' && <span className={`v3-bias-tag is-${kpis.bias_state === '平稳' ? 'ok' : 'warn'}`}>{kpis.bias_state}</span>}
          </article>
        ))}
      </section>

      <section className="card v3-balance-card">
        <div className="card-head v3-chart-head">
          <div>
            <h3 className="card-title">
              全公司产销平衡大盘（12 周滚动趋势）
              <InfoTip text="柱=实际产出/计划 MPS 产出；深色实线=实际销量；主色虚线=未来预测需求；浅紫带=P10–P90；红色实线=有效产能；红色虚线=设计最大产能。历史区纯白、未来区浅蓝。" />
            </h3>
            <p className="v3-chart-subtitle">实际产出 / 计划 MPS / 实际销量 / 未来需求 / 置信带 / 有效产能 / 设计产能 · 单位：{unit}</p>
          </div>
          <div className="seg-group">
            <button className={`seg-btn ${view === 'balance' ? 'active' : ''}`} onClick={() => setView('balance')}>产销平衡</button>
            <button className={`seg-btn ${view === 'inventory' ? 'active' : ''}`} onClick={() => setView('inventory')}>库存走势</button>
          </div>
        </div>

        <div className="v3-legend">
          {view === 'balance' ? (
            <>
              <span><i className="is-bar" />实际产出</span>
              <span><i className="is-plan" />计划 MPS 产出</span>
              <span><i className="is-sales" />实际销量</span>
              <span><i className="is-demand" />未来预测需求</span>
              <span><i className="is-band" />P10–P90</span>
              <span><i className="is-cap" />有效产能</span>
              <span><i className="is-design" />设计最大产能</span>
              {sim && <span><i className="is-sim-curve" />推演对比需求</span>}
            </>
          ) : (
            <>
              <span><i className="is-inventory" />预计库存</span>
              <span><i className="is-safety" />安全库存线</span>
            </>
          )}
        </div>

        <div className="v3-chart-canvas" style={{ height: chartHeight }}>
          <ResponsiveContainer width="100%" height="100%">
            {view === 'balance' ? (
              <ComposedChart data={displayPoints} margin={{ top: 56, right: 66, left: 8, bottom: 8 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                {firstHistory && lastHistory && (
                  <ReferenceArea x1={firstHistory.axis} x2={lastHistory.axis} fill="#FFFFFF" fillOpacity={1} ifOverflow="extendDomain" />
                )}
                {lastHistory && firstForecast && (
                  <ReferenceArea
                    x1={lastHistory.axis}
                    x2={points[points.length - 1]?.axis}
                    fill="#EFF6FF"
                    fillOpacity={1}
                    ifOverflow="extendDomain"
                    label={{ value: '未来预测与计划（未来8周）', position: 'insideTopRight', fill: '#2563eb', fontSize: 10.5, fontWeight: 600, dx: -8, dy: 4 }}
                  />
                )}
                <XAxis dataKey="axis" tick={{ fontSize: 11, fill: '#64748b' }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} tickMargin={8} />
                <YAxis tick={{ fontSize: 11, fill: '#64748b' }} tickFormatter={(v: number) => fmtNum(v, 1)} tickLine={false} axisLine={false} width={48} />
                <Tooltip cursor={{ stroke: '#4f46e5', strokeWidth: 1, strokeDasharray: '3 3' }} content={chartTooltip} />
                <Area isAnimationActive={false} type="monotone" dataKey="band" name="P10–P90" fill="#818cf8" fillOpacity={0.14} stroke="none" />
                <Bar isAnimationActive={false} dataKey="actual_output" name="实际产出" fill="#cbd5e1" stroke="#94a3b8" strokeWidth={1} barSize={18} radius={[3, 3, 0, 0]} />
                <Bar isAnimationActive={false} dataKey="planned_output" name="计划 MPS 产出" fill="#60a5fa" fillOpacity={0.85} barSize={18} radius={[3, 3, 0, 0]} />
                <Line isAnimationActive={false} type="monotone" dataKey="actual_sales" name="实际销量" stroke="#0f172a" strokeWidth={2.5} dot={false} connectNulls={false} />
                <Line isAnimationActive={false} type="monotone" dataKey="forecast_need" name="未来预测需求" stroke="#4f46e5" strokeWidth={2.5} strokeDasharray="6 4" dot={{ r: 3, fill: '#4f46e5', stroke: '#fff', strokeWidth: 1.5 }} connectNulls={false} />
                {sim && (
                  <Line isAnimationActive={false} type="monotone" dataKey="sim_forecast_need" name="推演对比需求" stroke="#f97316" strokeWidth={2.5} strokeDasharray="5 3" dot={false} connectNulls={false} />
                )}
                <Line isAnimationActive={false} type="monotone" dataKey="effective_capacity" name="有效产能" stroke="#dc2626" strokeWidth={2.5} dot={false} connectNulls />
                <Line isAnimationActive={false} type="monotone" dataKey="design_capacity" name="设计最大产能" stroke="#d97706" strokeWidth={2} strokeDasharray="5 4" dot={false} connectNulls />
                {lastHistory && firstForecast && (
                  <ReferenceLine
                    x={lastHistory.axis}
                    stroke="#f97316"
                    strokeWidth={1.8}
                    strokeDasharray="4 4"
                    label={(props) => <StartBadge viewBox={props.viewBox as RenderBox} />}
                  />
                )}
                {(() => {
                  const byWeek = new Map<string, NonNullable<CockpitV3['events']>>();
                  data.events.forEach((ev) => {
                    const list = byWeek.get(ev.week) ?? [];
                    list.push(ev);
                    byWeek.set(ev.week, list);
                  });
                  const nodes: JSX.Element[] = [];
                  byWeek.forEach((evs, wk) => {
                    const point = points.find((p) => p.week === wk);
                    if (!point || point.forecast_need == null) return;
                    evs.forEach((e, idx) => {
                      const isGap = e.kind === 'gap';
                      nodes.push(
                        <ReferenceDot
                          key={`${e.kind}-${e.week}`}
                          x={point.axis}
                          y={point.forecast_need ?? 0}
                          r={5}
                          fill={isGap ? '#dc2626' : '#f59e0b'}
                          fillOpacity={idx === 0 ? 1 : 0}
                          stroke="#fff"
                          strokeWidth={idx === 0 ? 2 : 0}
                          strokeOpacity={idx === 0 ? 1 : 0}
                          isFront
                          label={(props: { viewBox?: { x?: number; y?: number } }) => {
                            const cx = Number(props.viewBox?.x ?? 0);
                            const cy = Number(props.viewBox?.y ?? 0);
                            return (
                              <text
                                x={cx}
                                y={cy - 10 - idx * 18}
                                textAnchor="middle"
                                fill={isGap ? '#b91c1c' : '#b45309'}
                                fontSize={10.5}
                                fontWeight={700}
                              >
                                {e.label}
                              </text>
                            );
                          }}
                        />,
                      );
                    });
                  });
                  return nodes;
                })()}
              </ComposedChart>
            ) : (
              <ComposedChart data={inventoryPoints} margin={{ top: 36, right: 66, left: 8, bottom: 8 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                <ReferenceArea x1={firstHistory?.axis} x2={lastHistory?.axis} fill="#FFFFFF" fillOpacity={1} ifOverflow="extendDomain" />
                <ReferenceArea x1={lastHistory?.axis} x2={points[points.length - 1]?.axis} fill="#EFF6FF" fillOpacity={1} ifOverflow="extendDomain" />
                <XAxis dataKey="axis" tick={{ fontSize: 11, fill: '#64748b' }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} />
                <YAxis tick={{ fontSize: 11, fill: '#64748b' }} tickFormatter={(v: number) => fmtNum(v, 1)} tickLine={false} axisLine={false} width={48} />
                <Tooltip
                  content={({ active, payload }) => {
                    if (!active || !payload?.length) return null;
                    const row = payload[0]?.payload as { axis?: string; inventory?: number | null; safety_stock?: number | null } | undefined;
                    if (!row) return null;
                    return (
                      <ChartTooltipCard
                        theme="light"
                        title={`${row.axis || '—'} · 全网库存`}
                        rows={[
                          { label: '在库 + 在途', value: `${fmtNum(row.inventory, 1)} ${unit}`, color: '#2563eb', bold: true },
                          { label: '安全库存线', value: `${fmtNum(row.safety_stock, 1)} ${unit}`, color: '#f59e0b' },
                        ]}
                      />
                    );
                  }}
                />
                <Area isAnimationActive={false} type="monotone" dataKey="inventory" name="预计库存" stroke="#2563eb" strokeWidth={2.4} fill="#dbeafe" fillOpacity={0.7} connectNulls />
                <Line isAnimationActive={false} type="monotone" dataKey="safety_stock" name="安全库存线" stroke="#f59e0b" strokeWidth={1.8} strokeDasharray="6 4" dot={false} connectNulls />
              </ComposedChart>
            )}
          </ResponsiveContainer>
        </div>

        <div className="v3-phase-strip">
          <span className="is-history">历史实绩（近 4 周）</span>
          <span className="is-future">未来预测与计划（未来 8 周）</span>
        </div>

        <div className="v3-event-strip">
          {data.events.map((e) => (
            <button key={`${e.kind}-${e.week}-chip`} type="button" className={`v3-event-chip is-${e.kind}`} onClick={() => void handleSim(e.scenario)}>
              <strong>{compactDate(e.week)} · {e.label}</strong>
              <span>{e.reason} · {e.recommendation}</span>
            </button>
          ))}
          {!data.events.length && <span className="sub-text">当前窗口未识别到显著需求峰值或产能缺口</span>}
        </div>
      </section>

      <section className="v3-bottom-grid">
        <article className="card v3-alert-card">
          <div className="card-head">
            <h3 className="card-title">当前核心经营警示与决策推荐</h3>
            <span className="v3-count">{data.alerts.length} 项</span>
          </div>
          <div className="v3-alert-list">
            {data.alerts.map((a) => (
              <div className="v3-alert-item" key={a.id}>
                <div className="v3-alert-top">
                  <span className={`v3-alert-cat is-${a.category.includes('产能') ? 'cap' : a.category.includes('缺料') ? 'mat' : 'inv'}`}>{a.category}</span>
                  <span className={`pill ${a.level === '高' ? 'pill-risk' : 'pill-warn'}`}>{a.level}</span>
                  <strong>{a.title}</strong>
                </div>
                <p>{a.detail}</p>
                <div className="v3-alert-foot">
                  <span className="v3-impact">{a.impact_text} · 资金影响 {fmtNum(a.impact_cash / 10000, 1)} 万元</span>
                  <button type="button" className="btn btn-sm btn-soft" onClick={() => void handleSim(a.scenario)}>
                    一键模拟推演 →
                  </button>
                </div>
              </div>
            ))}
            {!data.alerts.length && <div className="empty-state">当前无重大经营警示</div>}
          </div>
        </article>

        <article className="card v3-risk-card">
          <div className="card-head">
            <h3 className="card-title">关键资源与供需风险洞察</h3>
            <button className="btn btn-sm btn-soft" onClick={() => navigate('/sop?tab=product&onlyRisk=1')}>看库存齐套 →</button>
          </div>
          <div className="v3-risk-block">
            <div className="v3-risk-title">缺货风险排行 Top 2</div>
            {data.resource_insights.stockout_top.map((x, idx) => (
              <div className="v3-risk-row" key={x.sku_id}>
                <span className="v3-rank">{idx + 1}</span>
                <div><strong>{x.sku_name}</strong><small>{x.sku_id} · 周均需求 {fmtNum(x.weekly_demand, 0)}</small></div>
                <span className="v3-risk-num is-risk">覆盖 {x.coverage_days} 天</span>
              </div>
            ))}
          </div>
          <div className="v3-risk-block">
            <div className="v3-risk-title">库存积压 / 临期预警 Top 2</div>
            {data.resource_insights.overstock_top.map((x, idx) => (
              <div className="v3-risk-row" key={x.sku_id}>
                <span className="v3-rank">{idx + 1}</span>
                <div><strong>{x.sku_name}</strong><small>{x.sku_id} · {x.status}</small></div>
                <span className="v3-risk-num is-warn">在库 {fmtNum(x.on_hand, 0)}</span>
              </div>
            ))}
          </div>
          <div className="v3-bottleneck-strip">
            <span>瓶颈产线 <strong>{data.resource_insights.bottleneck_line?.line_name || '—'}</strong> · 负荷 {data.resource_insights.bottleneck_line?.load_pct ?? '—'}%</span>
            <span>紧缺物料 <strong>{data.resource_insights.scarce_material?.material_name || '—'}</strong> · 缺口 {fmtNum(data.resource_insights.scarce_material?.gap_qty, 0)} {data.resource_insights.scarce_material?.unit || ''}</span>
          </div>
        </article>
      </section>

      {simState.active && (
        <div className="v3-sim-note">
          全站平行推演已激活：上方 KPI 与曲线为推演对比值，正式发布前不覆盖生效计划。
          <button className="btn btn-sm btn-soft" onClick={openGlobalSim}>查看推演草稿 →</button>
        </div>
      )}
    </div>
  );
}