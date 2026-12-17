import { fmtNum } from '../api/client';
import type { BalancedChartPoint, TimeGranularity } from './ChartUtils';

const DAY_MS = 86_400_000;

export interface EventWeekImpact {
  week_start: string;
  week_end: string;
  delta_qty: number;
}

export type EventSide = 'demand' | 'supply';

const SUPPLY_EVENT_TYPES = new Set(['供应/缺货', '缺货', '停产', '供应', '产能', '产线超载', '设备检修']);
const SUPPLY_EVENT_KEYWORDS = ['产线超载', '超载', '设备检修', '停机', '缺料', '供应中断', '产能受限'];

export interface SalesEvent {
  event_id: string;
  event_type: string;
  side?: EventSide;
  sku_id: string;
  sku_name: string;
  start_week: string;
  end_week: string;
  total_impact: number;
  status: string;
  owner: string;
  reason: string;
  created_at: string;
  source: string;
  notes?: string;
  weeks?: EventWeekImpact[];
}

export interface EventPointItem {
  event_id: string;
  event_type: string;
  reason: string;
  delta: number;
  week_start: string;
  status: string;
  owner: string;
}

export interface EventPointBucket {
  key: string;
  items: EventPointItem[];
  total: number;
}

export interface EventBarItem extends EventPointItem {
  pointKey: string;
  phase: 'history' | 'forecast';
  dateLabel: string;
  timingLabel: '已发生' | '预计';
}

function parseDate(raw: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}/.test(raw)) return null;
  const [y, m, d] = raw.slice(0, 10).split('-').map(Number);
  if (!y || !m || !d) return null;
  const ms = Date.UTC(y, m - 1, d);
  return Number.isNaN(ms) ? null : ms;
}

function isoDate(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

function weekStartsBetween(start: string, end: string): string[] {
  const startMs = parseDate(start);
  const endMs = parseDate(end || start);
  if (startMs == null || endMs == null || endMs < startMs) return [];
  const count = Math.min(52, Math.floor((endMs - startMs) / (7 * DAY_MS)) + 1);
  return Array.from({ length: count }, (_, idx) => isoDate(startMs + idx * 7 * DAY_MS));
}

/** 后端事件详情可能只有 total_impact；没有逐周明细时按周均匀拆分，避免只把事件挂在第一天。 */
export function expandEventWeeks(event: SalesEvent): EventWeekImpact[] {
  if (event.weeks?.length) return event.weeks;
  const starts = weekStartsBetween(event.start_week, event.end_week || event.start_week);
  if (!starts.length) return [];
  const total = Number(event.total_impact) || 0;
  const each = total / starts.length;
  return starts.map((week_start) => ({
    week_start,
    week_end: isoDate((parseDate(week_start) || 0) + 6 * DAY_MS),
    delta_qty: each,
  }));
}

/** 需求侧事件与供给侧异常必须分流，产线超载/检修等不得进入需求事件清单。 */
export function eventSide(event: SalesEvent): EventSide {
  if (event.side === 'demand' || event.side === 'supply') return event.side;
  if (SUPPLY_EVENT_TYPES.has(event.event_type)) return 'supply';
  const text = `${event.event_type}${event.reason || ''}`;
  return SUPPLY_EVENT_KEYWORDS.some((keyword) => text.includes(keyword)) ? 'supply' : 'demand';
}

/** 将周起始日映射到当前图表节点；周视图精确到周，月视图取自然月。 */
export function resolvePointKey(
  points: BalancedChartPoint[],
  weekStart: string,
  granularity: TimeGranularity
): string | null {
  if (granularity === 'year') {
    return points.find((point) => point.phase === 'forecast')?.key || points[0]?.key || null;
  }
  const period = granularity === 'week' ? weekStart.slice(0, 10) : weekStart.slice(0, 7);
  const forecast = points.find((point) => point.phase === 'forecast' && point.key.endsWith(`:${period}`));
  if (forecast) return forecast.key;
  const history = points.find((point) => point.phase === 'history' && point.key.endsWith(`:${period}`));
  return history?.key || null;
}

/** 按图表节点聚合事件。调用方按需只传入已采纳 / 待审事件。 */
export function buildEventAttribution(
  events: SalesEvent[],
  points: BalancedChartPoint[],
  granularity: TimeGranularity,
): Map<string, EventPointBucket> {
  const buckets = new Map<string, EventPointBucket>();
  events.filter((event) => eventSide(event) === 'demand').forEach((event) => {
    expandEventWeeks(event).forEach((week) => {
      const key = resolvePointKey(points, week.week_start, granularity);
      if (!key) return;
      const delta = Number(week.delta_qty);
      if (!Number.isFinite(delta)) return;
      const bucket = buckets.get(key) || { key, items: [], total: 0 };
      bucket.items.push({
        event_id: event.event_id,
        event_type: event.event_type,
        reason: event.reason || event.event_type || '业务事件',
        delta,
        week_start: week.week_start,
        status: event.status,
        owner: event.owner,
      });
      bucket.total += delta;
      buckets.set(key, bucket);
    });
  });
  return buckets;
}

/** 当前图表窗口内影响最大的事件，最多 4 条，供图下归因条使用。 */
export function buildEventBarItems(
  events: SalesEvent[],
  points: BalancedChartPoint[],
  granularity: TimeGranularity,
  limit = 4,
): EventBarItem[] {
  const items: EventBarItem[] = [];
  events.filter((event) => eventSide(event) === 'demand').forEach((event) => {
    if (event.status !== '已采纳' && event.status !== '待审核') return;
    const rows = expandEventWeeks(event);
    let anchorKey = '';
    let anchorWeek = '';
    let visibleDelta = 0;
    rows.forEach((week) => {
      const key = resolvePointKey(points, week.week_start, granularity);
      if (!key) return;
      visibleDelta += Number(week.delta_qty) || 0;
      if (!anchorKey) {
        anchorKey = key;
        anchorWeek = week.week_start;
      }
    });
    if (!anchorKey || Math.abs(visibleDelta) < 0.5) return;
    const anchorPoint = points.find((candidate) => candidate.key === anchorKey);
    const anchorPhase: 'history' | 'forecast' = anchorPoint?.phase === 'history' ? 'history' : 'forecast';
    items.push({
      event_id: event.event_id,
      event_type: event.event_type,
      reason: event.reason || event.event_type || '业务事件',
      delta: visibleDelta,
      week_start: anchorWeek,
      status: event.status,
      owner: event.owner,
      pointKey: anchorKey,
      phase: anchorPhase,
      dateLabel: anchorWeek.slice(5).replace('-', '/'),
      timingLabel: anchorPhase === 'history' ? '已发生' : '预计',
    });
  });
  return items.sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta)).slice(0, limit);
}

/** 紧凑三段式原因：具体动因 + 方向与幅度，控制在 22 字以内。 */
export function compactEventReason(reason: string, delta: number, unit = '箱'): string {
  const amount = `${delta >= 0 ? '+' : ''}${fmtNum(delta, 0)} ${unit}`;
  const base = (reason || '业务事件').replace(/\s+/g, ' ').trim();
  const maxBase = Math.max(5, 22 - amount.length - 1);
  const clipped = base.length > maxBase ? `${base.slice(0, maxBase)}…` : base;
  return `${clipped} ${amount}`;
}

/** 将同一节点内相同原因合并，Top N + “等 N 项”，用于 Tooltip 与事件点摘要。 */
export function compactEventSummary(items: EventPointItem[], unit = '箱', max = 2): string {
  const groups = new Map<string, { reason: string; delta: number }>();
  items.forEach((item) => {
    const reason = (item.reason || item.event_type || '业务事件').trim();
    const group = groups.get(reason) || { reason, delta: 0 };
    group.delta += item.delta;
    groups.set(reason, group);
  });
  const sorted = Array.from(groups.values()).sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta));
  if (!sorted.length) return '';
  const shown = sorted.slice(0, max).map((group) => compactEventReason(group.reason, group.delta, unit));
  return `${shown.join('、')}${sorted.length > max ? ` 等 ${sorted.length} 项` : ''}`;
}

/** 没有人工事件但存在明显因子修正时，用与周期贴合的业务因子解释。 */
export function factorReason(point: BalancedChartPoint, granularity: TimeGranularity, unit = '箱'): string | null {
  if (point.phase !== 'forecast' || point.eventDelta == null || Math.abs(point.eventDelta) < 0.5) return null;
  const period = point.key.split(':')[1] || '';
  const month = granularity === 'month' ? Number(period.slice(5, 7)) : Number(period.slice(5, 7));
  let label = '渠道季节性补货';
  if (month === 1 || month === 2) label = '春节前置备货';
  else if (month === 9 || month === 10) label = '中秋国庆礼盒备货';
  else if (month === 12) label = '年末商超补货';
  else if (month >= 6 && month <= 8) label = '饮料旺季补货';
  return compactEventReason(label, point.eventDelta, unit);
}
