import { fmtNum } from '../../api/client';
import type { BasketItem, BasketParams, SandboxComparison } from '../../store/AppContext';

export const QUICK_EXAMPLES = [
  '主力产线今天突发故障',
  '1 号线周四故障，暂不确定修复时长',
  '主产线今日降速运行，效率降低 30%',
  '明天全厂限电停产 4 小时',
  '客户反馈核心产品下周订单预计上浮 30%',
  '主要原料采购价上涨 10%',
  '关键辅料到货延迟 3 天',
];

export const SOURCE_TAG: Record<string, { label: string; cls: string }> = {
  manual: { label: '手输消息', cls: 'is-manual' },
  intel: { label: '行业情报', cls: 'is-intel' },
  weather: { label: '天气信号', cls: 'is-weather' },
  file: { label: '附件识别', cls: 'is-intel' },
  voice: { label: '语音输入', cls: 'is-manual' },
};

export const FACTOR_LABEL: Record<string, string> = {
  demand: '需求变动',
  promo: '促销/活动',
  weather: '天气影响',
  cost: '成本冲击',
  capacity: '产能/停机',
  supply: '物料/到货',
  utility_outage: '公用/全厂停限',
  warehouse_env_limit: '仓储/环境限产',
  order_cut: '订单削减/砍单',
};

export interface SavedScenarioItem {
  scenario_id: string;
  session_id: string;
  factory_code: string;
  name: string;
  tier: 'draft' | 'saved' | 'published' | string;
  note?: string;
  actor?: string;
  created_at?: string;
  kpis?: Record<string, number>;
  basket_count?: number;
}

export interface ScenarioCompareMetric {
  key: string;
  label: string;
  unit: string;
  val_a: number;
  val_b: number;
  diff_b_vs_a: number;
  winner: 'a' | 'b' | 'tie' | string;
}

export interface ScenarioCompareResp {
  scenario_a: SavedScenarioItem;
  scenario_b: SavedScenarioItem;
  metrics: ScenarioCompareMetric[];
  wins_a: number;
  wins_b: number;
  recommended: string;
  summary: string;
}

export interface EditDraft {
  raw_input: string;
  pct: string;
  cost_shock_pct: string;
  hours: string;
  line_code: string;
  delay_days: string;
  material_id: string;
  weeks_count: string;
  categories: string;
}

export function toDraft(it: BasketItem): EditDraft {
  const p = it.parsed?.params || {};
  return {
    raw_input: it.raw_input || '',
    pct: p.pct !== undefined ? String(p.pct) : '',
    cost_shock_pct: p.cost_shock_pct !== undefined ? String(p.cost_shock_pct) : '',
    hours: p.hours !== undefined ? String(p.hours) : '',
    line_code: String(p.line_code || ''),
    delay_days: p.delay_days !== undefined ? String(p.delay_days) : '',
    material_id: String(p.material_id || ''),
    weeks_count: p.weeks_count !== undefined ? String(p.weeks_count) : '',
    categories: Array.isArray(p.categories) ? p.categories.join('/') : '',
  };
}

export function paramChips(it: BasketItem): string[] {
  const p: BasketParams = it.parsed?.params || {};
  const ft = it.parsed?.factor_type || String(p.factor_type || 'demand');
  const chips: string[] = [];
  const scope = Array.isArray(p.categories) && p.categories.length
    ? p.categories.includes('all')
      ? '全品类'
      : p.categories.join(' / ')
    : '全品类';
  if (ft === 'cost') {
    if (p.cost_shock_pct !== undefined) chips.push(`成本 ${Number(p.cost_shock_pct) > 0 ? '+' : ''}${p.cost_shock_pct}%`);
    chips.push(`范围：${scope}`);
    if (p.weeks_count) chips.push(`持续 ${p.weeks_count} 周`);
  } else if (ft === 'capacity') {
    chips.push(`产线：${p.line_code || 'L4'}`);
    if (p.down_type) chips.push(String(p.down_type));
    if (p.degraded_speed_pct !== undefined && Number(p.degraded_speed_pct) < 100) {
      chips.push(`降速至 ${p.degraded_speed_pct}%`);
    }
    if (p.hours !== undefined) chips.push(`${p.unknown_duration ? '暂按 ' : '停机 '}${p.hours} 小时`);
    if (p.start_date) chips.push(`开始：${p.start_date}`);
    if (p.unknown_duration) chips.push('修复时长待定 · 支持3档MTTR');
  } else if (ft === 'utility_outage' || ft === 'warehouse_env_limit') {
    const lines = Array.isArray(p.affected_lines) ? (p.affected_lines as string[]) : [];
    chips.push(`波及 ${lines.length || 6} 条产线`);
    if (p.degraded_speed_pct !== undefined && Number(p.degraded_speed_pct) < 100) {
      chips.push(`限产至 ${p.degraded_speed_pct}%`);
    } else if (p.hours !== undefined) {
      chips.push(`停限 ${p.hours} 小时`);
    }
    if (p.start_date) chips.push(`开始：${p.start_date}`);
  } else if (ft === 'supply') {
    chips.push(`物料：${p.material_id || '—'}`);
    if (p.delay_days !== undefined) chips.push(`延迟 ${p.delay_days} 天`);
    chips.push(`范围：${scope}`);
  } else {
    if (p.pct !== undefined) chips.push(`幅度 ${Number(p.pct) > 0 ? '+' : ''}${p.pct}%`);
    chips.push(`范围：${scope}`);
    if (p.weeks_count) chips.push(`持续 ${p.weeks_count} 周`);
    if (p.start_offset) chips.push(`从第 ${Number(p.start_offset) + 1} 周开始`);
    if (p.start_date) chips.push(`开始：${p.start_date}`);
  }
  return chips;
}

export function parseNum(v: string): number | undefined {
  if (v === '' || v === null || v === undefined) return undefined;
  const n = Number(v);
  return Number.isFinite(n) ? n : undefined;
}

export interface MetricRow {
  key: string;
  label: string;
  unit: string;
  formalKey: string;
  sandboxKey?: string;
  formalVal: number;
  sandboxVal: number;
  delta: number;
  deltaText: string;
  kind: 'neutral' | 'higher_good' | 'lower_good' | 'load';
}

export function buildMetrics(comp: SandboxComparison | undefined, baseUom = '箱'): MetricRow[] {
  if (!comp?.formal || !comp?.sandbox) return [];
  const f = comp.formal as unknown as Record<string, number>;
  const s = comp.sandbox as unknown as Record<string, number>;
  const d = comp.delta as unknown as Record<string, number>;
  const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : 0);
  const demandDelta = num(d.demand_total_qty_delta ?? (num(s.demand_total_qty) - num(f.demand_total_qty)));
  const demandPct = num(d.demand_total_pct);
  // 产销缺口 = 正数表示尚未被排产覆盖的需求箱数（用 需求 − 已排产 计算，避免把负号差额误读为「负订单」）
  const formalGapQty = Math.max(0, num(f.demand_total_qty) - num(f.scheduled_total_qty));
  const sandboxGapQty = Math.max(0, num(s.demand_total_qty) - num(s.scheduled_total_qty));
  const gapDelta = sandboxGapQty - formalGapQty;
  const formalWb = (comp.formal as unknown as { financial_whitebox?: Record<string, number> })?.financial_whitebox;
  const sandboxWb = (comp.sandbox as unknown as { financial_whitebox?: Record<string, number> })?.financial_whitebox;
  const formalRevWan = num(f.sales_revenue_wan) || num(formalWb?.sales_revenue_wan) || (num(formalWb?.sales_revenue_yuan ?? formalWb?.revenue_yuan) / 10000);
  const sandboxRevWan = num(s.sales_revenue_wan) || num(sandboxWb?.sales_revenue_wan) || (num(sandboxWb?.sales_revenue_yuan ?? sandboxWb?.revenue_yuan) / 10000);
  const revDeltaWan = d.sales_revenue_delta_wan !== undefined ? num(d.sales_revenue_delta_wan) : (sandboxRevWan - formalRevWan);
  const profitDeltaWan = d.net_profit_delta_wan !== undefined ? num(d.net_profit_delta_wan) : (num(s.net_profit_wan) - num(f.net_profit_wan));
  const rows: MetricRow[] = [
    {
      key: 'demand',
      label: '总需求',
      unit: baseUom,
      formalKey: 'demand_total_qty',
      formalVal: num(f.demand_total_qty),
      sandboxVal: num(s.demand_total_qty),
      delta: demandDelta,
      deltaText: `${demandDelta > 0 ? '+' : ''}${fmtNum(demandDelta, 0)} ${baseUom} (${demandPct > 0 ? '+' : ''}${fmtNum(demandPct, 2)}%)`,
      kind: 'neutral',
    },
    {
      key: 'max_load',
      label: '全厂最高产线负荷',
      unit: '%',
      formalKey: 'max_line_load_pct',
      formalVal: num(f.max_line_load_pct),
      sandboxVal: num(s.max_line_load_pct),
      delta: num(d.max_line_load_pct),
      deltaText: `${num(d.max_line_load_pct) > 0 ? '+' : ''}${fmtNum(num(d.max_line_load_pct), 1)} pt`,
      kind: 'load',
    },
    {
      key: 'avg_load',
      label: '平均产能负荷',
      unit: '%',
      formalKey: 'avg_load_pct',
      formalVal: num(f.avg_load_pct),
      sandboxVal: num(s.avg_load_pct),
      delta: num(d.avg_load_pct),
      deltaText: `${num(d.avg_load_pct) > 0 ? '+' : ''}${fmtNum(num(d.avg_load_pct), 1)} pt`,
      kind: 'load',
    },
    {
      key: 'kitting',
      label: '齐套率',
      unit: '%',
      formalKey: 'kitting_rate_pct',
      formalVal: num(f.kitting_rate_pct),
      sandboxVal: num(s.kitting_rate_pct),
      delta: num(d.kitting_delta_pct ?? d.kitting_rate_delta),
      deltaText: `${num(d.kitting_delta_pct ?? d.kitting_rate_delta) > 0 ? '+' : ''}${fmtNum(num(d.kitting_delta_pct ?? d.kitting_rate_delta), 1)} pt`,
      kind: 'higher_good',
    },
    {
      key: 'otd',
      label: '订单准时交付率',
      unit: '%',
      formalKey: 'otd_pct',
      formalVal: num(f.otd_pct),
      sandboxVal: num(s.otd_pct),
      delta: num(d.otd_pct),
      deltaText: `${num(d.otd_pct) > 0 ? '+' : ''}${fmtNum(num(d.otd_pct), 1)} pt`,
      kind: 'higher_good',
    },
    {
      key: 'sales_revenue',
      label: '14 天排产预计销售金额',
      unit: '万元',
      formalKey: 'sales_revenue_wan',
      formalVal: formalRevWan,
      sandboxVal: sandboxRevWan,
      delta: revDeltaWan,
      deltaText: `${revDeltaWan > 0 ? '+' : ''}${fmtNum(revDeltaWan, 2)} 万元`,
      kind: 'higher_good',
    },
    {
      key: 'profit',
      label: '14 天排程净贡献',
      unit: '万元',
      formalKey: 'net_profit_wan',
      formalVal: num(f.net_profit_wan),
      sandboxVal: num(s.net_profit_wan),
      delta: profitDeltaWan,
      deltaText: `${profitDeltaWan > 0 ? '+' : ''}${fmtNum(profitDeltaWan, 2)} 万元`,
      kind: 'higher_good',
    },
    ...(num(s.downtime_loss_yuan) > 0 || num(f.downtime_loss_yuan) > 0
      ? [{
          key: 'downtime_loss',
          label: '突发停机直接损失（空转/折旧）',
          unit: '元',
          formalKey: 'downtime_loss_yuan',
          formalVal: num(f.downtime_loss_yuan),
          sandboxVal: num(s.downtime_loss_yuan),
          delta: num(d.downtime_loss_yuan_delta ?? (num(s.downtime_loss_yuan) - num(f.downtime_loss_yuan))),
          deltaText: `${num(d.downtime_loss_yuan_delta) > 0 ? '+' : ''}${fmtNum(num(d.downtime_loss_yuan_delta), 0)} 元`,
          kind: 'lower_good' as const,
        }]
      : []),
    {
      key: 'gap',
      label: '产销缺口',
      unit: '箱',
      formalKey: 'gap_cases',
      formalVal: formalGapQty,
      sandboxVal: sandboxGapQty,
      delta: gapDelta,
      deltaText: `${gapDelta > 0 ? '+' : ''}${fmtNum(gapDelta, 0)} 箱`,
      kind: 'lower_good',
    },
    {
      key: 'cost',
      label: '额外加班成本',
      unit: '元',
      formalKey: 'overtime_cost_yuan',
      formalVal: num(f.overtime_cost_yuan),
      sandboxVal: num(s.overtime_cost_yuan),
      delta: num(d.extra_cost_yuan),
      deltaText: `${num(d.extra_cost_yuan) > 0 ? '+' : ''}${fmtNum(num(d.extra_cost_yuan), 0)} 元`,
      kind: 'lower_good',
    },
  ];
  return rows;
}

export function deltaTone(row: MetricRow): string {
  if (Math.abs(row.delta) < 0.0001) return 'is-flat';
  if (row.kind === 'higher_good') return row.delta > 0 ? 'is-good' : 'is-bad';
  if (row.kind === 'lower_good') return row.delta < 0 ? 'is-good' : 'is-bad';
  if (row.kind === 'load') return row.delta > 0 ? 'is-warn' : 'is-relief';
  return 'is-neutral';
}

