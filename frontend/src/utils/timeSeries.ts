/**
 * 全站统一时序图表工具引擎（对标 SAP IBP / o9 / Power BI / PostHog）：
 * - 自适应时间粒度（自动 / 周 / 月 / 季）
 * - 聚合口径（总量 / 周均，彻底消除 4 周月 vs 5 周月假波浪与首尾残月断崖）
 * - 不完整周期识别（残月 / 残季标注）
 * - 高密度 X 轴与节假日标签防碰撞抽稀
 * - 日期区间合法性校验（阻止反向日期静默透传）
 */

export type GranularityChoice = 'auto' | 'week' | 'month' | 'quarter';
export type EffectiveGranularity = 'week' | 'month' | 'quarter';
export type AggregationMode = 'sum' | 'weekly_avg';

export function resolveGranularity(choice: GranularityChoice, weekCount: number): EffectiveGranularity {
  if (choice !== 'auto') return choice;
  if (weekCount > 78) return 'quarter';
  if (weekCount > 20) return 'month';
  return 'week';
}

export function granularityLabel(g: EffectiveGranularity): string {
  if (g === 'quarter') return '季';
  if (g === 'month') return '月';
  return '周';
}

export function monthKeyOf(isoDate: string): string {
  return isoDate.slice(0, 7);
}

export function quarterKeyOf(isoDate: string): string {
  const y = isoDate.slice(0, 4);
  const m = Number(isoDate.slice(5, 7)) || 1;
  const q = Math.ceil(m / 3);
  return `${y}-Q${q}`;
}

export function formatQuarterAxis(qk: string): string {
  return qk.replace('-', ' ');
}

export function isPartialPeriod(granularity: EffectiveGranularity, bucketWeeks: number): boolean {
  if (granularity === 'month') return bucketWeeks > 0 && bucketWeeks < 4;
  if (granularity === 'quarter') return bucketWeeks > 0 && bucketWeeks < 11;
  return false;
}

/**
 * 动态计算横轴刻度显示索引：保证任意跨度（如 50 周）在视口内始终保持约 10~13 个不重叠刻度。
 */
export function shouldShowAxisTick(index: number, total: number, maxTicks = 12): boolean {
  if (total <= maxTicks) return true;
  const step = Math.ceil(total / maxTicks);
  if (index === 0) return true;
  if (index === total - 1) return true;
  // 避免倒数第二个刻度与最后一个刻度贴得太近
  if (total - 1 - index < Math.max(2, Math.floor(step * 0.65))) return false;
  return index % step === 0;
}

/**
 * 高密度图表自动隐藏背景柱子（对标 Power BI 规范：>24 个点时用纯折线避免柱子成栅栏）。
 */
export function shouldAutoHideBars(pointCount: number): boolean {
  return pointCount > 24;
}

/**
 * 长区间自动启用底部 Brush 缩放滑块。
 */
export function shouldShowBrush(pointCount: number): boolean {
  return pointCount > 16;
}

/**
 * 节假日/大促标签防重复与防碰撞抽稀：
 * 1) 相邻同文案去重（如月视图连续两月都命中“中秋备货”时只保留首个）；
 * 2) 高密度区间内保证任意两个展示的节假日标签之间至少间隔 minGap 个槽位。
 */
export function pickVisibleHolidayIndices(
  labels: Array<string | null | undefined>,
  totalPoints: number,
): Set<number> {
  const visible = new Set<number>();
  const minGap = totalPoints > 36 ? 4 : totalPoints > 20 ? 3 : totalPoints > 12 ? 2 : 1;
  let lastShownIdx = -999;
  let lastShownText = '';

  labels.forEach((raw, idx) => {
    const txt = (raw || '').trim();
    if (!txt) return;
    if (txt === lastShownText && idx - lastShownIdx <= Math.max(2, minGap)) return;
    if (idx - lastShownIdx < minGap) return;
    visible.add(idx);
    lastShownIdx = idx;
    lastShownText = txt;
  });

  return visible;
}

export interface DateRangeCheck {
  valid: boolean;
  error?: string;
}

export function validateDateRange(start: string, end: string): DateRangeCheck {
  if (start && end && start > end) {
    return {
      valid: false,
      error: `结束日期（${end}）不能早于开始日期（${start}），请重新选择或点击自动对调。`,
    };
  }
  return { valid: true };
}
