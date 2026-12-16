import React from 'react';
import { fmtNum } from '../api/client';

/**
 * 将周起始日（如 2026-12-07）格式化为清晰周区间：2026-12-07 ~ 12-13
 */
export function formatWeekRange(weekStart?: string): string {
  if (!weekStart || !/^\d{4}-\d{2}-\d{2}$/.test(weekStart)) return weekStart || '';
  const [y, m, d] = weekStart.split('-').map(Number);
  const start = new Date(Date.UTC(y, m - 1, d));
  const end = new Date(start.getTime() + 6 * 86400000);
  const ey = end.getUTCFullYear();
  const em = String(end.getUTCMonth() + 1).padStart(2, '0');
  const ed = String(end.getUTCDate()).padStart(2, '0');
  if (ey !== y) {
    return `${weekStart} ~ ${ey}-${em}-${ed}`;
  }
  return `${weekStart} ~ ${em}-${ed}`;
}

/**
 * 给数组中的每周生成清晰的 X 轴标签：
 * - 第一周或发生跨年时显示「YY/MM/DD」，如 26/09/14、27/01/04
 * - 同年其余周显示「MM/DD」，如 12/07
 */
export function buildWeekAxisLabels(weeks: string[]): string[] {
  let prevYear = '';
  return weeks.map((ws, idx) => {
    if (!ws || ws.length < 10) return ws || '';
    const yr = ws.slice(0, 4);
    const md = ws.slice(5).replace('-', '/');
    const needYear = idx === 0 || (prevYear !== '' && yr !== prevYear);
    prevYear = yr;
    return needYear ? `${yr.slice(2)}/${md}` : md;
  });
}

/**
 * Y 轴中文件数刻度格式化：规整、零歧义
 * 例：0 -> 0，5000 -> 5千，15000 -> 1.5万，20000 -> 2万，650 -> 650
 */
export function formatQtyAxis(v: number): string {
  if (!Number.isFinite(v)) return '';
  if (v === 0) return '0';
  const abs = Math.abs(v);
  const sign = v < 0 ? '-' : '';
  if (abs >= 10000) {
    const w = abs / 10000;
    const text = Number.isInteger(w) ? String(w) : w.toFixed(1).replace(/\.0$/, '');
    return `${sign}${text}万`;
  }
  if (abs >= 1000) {
    const k = abs / 1000;
    const text = Number.isInteger(k) ? String(k) : k.toFixed(1).replace(/\.0$/, '');
    return `${sign}${text}千`;
  }
  return `${sign}${Math.round(abs)}`;
}

/**
 * 紧凑型点标签格式化（与纵轴统一使用中文「千/万」，避免中英混排）
 */
export function formatCompactQty(v: number): string {
  if (!Number.isFinite(v)) return '';
  const abs = Math.abs(v);
  const sign = v < 0 ? '-' : '';
  if (abs >= 10000) {
    return `${sign}${(abs / 10000).toFixed(2).replace(/\.?0+$/, '')}万`;
  }
  if (abs >= 1000) {
    return `${sign}${(abs / 1000).toFixed(1).replace(/\.0$/, '')}千`;
  }
  return `${sign}${Math.round(abs)}`;
}

/**
 * 计算规整的 Y 轴上限，让刻度自动落到 5千 / 1万 / 2万 等整洁档位
 */
export function niceAxisUpper(maxVal: number): number {
  if (!Number.isFinite(maxVal) || maxVal <= 0) return 100;
  const padded = maxVal * 1.12;
  const exp = Math.pow(10, Math.floor(Math.log10(padded)));
  const frac = padded / exp;
  let niceFrac = 10;
  if (frac <= 1.2) niceFrac = 1.2;
  else if (frac <= 1.5) niceFrac = 1.5;
  else if (frac <= 2) niceFrac = 2;
  else if (frac <= 2.5) niceFrac = 2.5;
  else if (frac <= 3) niceFrac = 3;
  else if (frac <= 4) niceFrac = 4;
  else if (frac <= 5) niceFrac = 5;
  else if (frac <= 6) niceFrac = 6;
  else if (frac <= 8) niceFrac = 8;
  return Math.ceil(niceFrac * exp);
}

export interface ChartViewBox {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

/** 预测起点胶囊：挂在历史 / 预测分界线上方，不压住折线峰值。 */
export function PredictionStartPill({ viewBox }: { viewBox?: ChartViewBox }) {
  const x = (viewBox?.x ?? 0) + 6;
  const y = Math.max(2, (viewBox?.y ?? 0) - 20);
  return (
    <g className="chart-prediction-pill" transform={`translate(${x}, ${y})`} pointerEvents="none">
      <rect x={0} y={0} width={58} height={18} rx={9} />
      <text x={29} y={12.5} textAnchor="middle" fontSize={10} fontWeight={700}>
        预测起点
      </text>
    </g>
  );
}

export interface TooltipRow {
  label: string;
  value: string;
  color?: string;
  bold?: boolean;
}

export function ChartTooltipCard({
  title,
  badge,
  badgeTone = 'neutral',
  rows,
  note,
  noteTone = 'neutral',
  footer,
  footerTone = 'neutral',
  theme = 'light',
  minWidth = 238,
  maxWidth = 322,
}: {
  title: string;
  badge?: string;
  badgeTone?: 'history' | 'forecast' | 'risk' | 'ok' | 'neutral';
  rows: TooltipRow[];
  note?: string;
  noteTone?: 'risk' | 'ok' | 'warn' | 'neutral';
  footer?: string;
  footerTone?: 'risk' | 'ok' | 'warn' | 'neutral';
  theme?: 'light' | 'dark';
  minWidth?: number;
  maxWidth?: number;
}) {
  const isDark = theme === 'dark';
  const badgeStyle: Record<string, React.CSSProperties> = isDark
    ? {
        history: { background: 'rgba(148, 163, 184, 0.18)', color: '#e2e8f0', border: '1px solid rgba(148, 163, 184, 0.28)' },
        forecast: { background: 'rgba(99, 102, 241, 0.24)', color: '#c7d2fe', border: '1px solid rgba(129, 140, 248, 0.36)' },
        risk: { background: 'rgba(244, 63, 94, 0.2)', color: '#fecdd3', border: '1px solid rgba(251, 113, 133, 0.36)' },
        ok: { background: 'rgba(16, 185, 129, 0.18)', color: '#a7f3d0', border: '1px solid rgba(52, 211, 153, 0.32)' },
        neutral: { background: 'rgba(148, 163, 184, 0.16)', color: '#e2e8f0', border: '1px solid rgba(148, 163, 184, 0.24)' },
      }
    : {
        history: { background: '#f1f5f9', color: '#475569', border: '1px solid #cbd5e1' },
        forecast: { background: '#f5f3ff', color: '#6d28d9', border: '1px solid #ddd6fe' },
        risk: { background: '#fef2f2', color: '#b91c1c', border: '1px solid #fecaca' },
        ok: { background: '#ecfdf5', color: '#047857', border: '1px solid #a7f3d0' },
        neutral: { background: '#f8fafc', color: '#475569', border: '1px solid #e2e8f0' },
      };
  const footerStyle: Record<string, React.CSSProperties> = isDark
    ? {
        risk: { background: 'rgba(244, 63, 94, 0.12)', color: '#fecdd3', borderTop: '1px solid rgba(251, 113, 133, 0.22)' },
        ok: { background: 'rgba(16, 185, 129, 0.1)', color: '#a7f3d0', borderTop: '1px solid rgba(52, 211, 153, 0.2)' },
        warn: { background: 'rgba(245, 158, 11, 0.12)', color: '#fde68a', borderTop: '1px solid rgba(251, 191, 36, 0.22)' },
        neutral: { background: 'rgba(148, 163, 184, 0.1)', color: '#cbd5e1', borderTop: '1px solid rgba(148, 163, 184, 0.18)' },
      }
    : {
        risk: { background: '#fef2f2', color: '#b91c1c', borderTop: '1px solid #fecaca' },
        ok: { background: '#ecfdf5', color: '#047857', borderTop: '1px solid #a7f3d0' },
        warn: { background: '#fffbeb', color: '#92400e', borderTop: '1px solid #fde68a' },
        neutral: { background: '#f8fafc', color: '#475569', borderTop: '1px solid #e2e8f0' },
      };
  const noteStyle: Record<string, React.CSSProperties> = isDark
    ? {
        risk: { background: 'rgba(244, 63, 94, 0.1)', color: '#fecdd3', borderLeft: '3px solid #fb7185' },
        ok: { background: 'rgba(16, 185, 129, 0.08)', color: '#a7f3d0', borderLeft: '3px solid #34d399' },
        warn: { background: 'rgba(245, 158, 11, 0.1)', color: '#fde68a', borderLeft: '3px solid #fbbf24' },
        neutral: { background: 'rgba(148, 163, 184, 0.1)', color: '#cbd5e1', borderLeft: '3px solid #94a3b8' },
      }
    : {
        risk: { background: '#fff7f7', color: '#9f1239', borderLeft: '3px solid #ef4444' },
        ok: { background: '#f7fefb', color: '#065f46', borderLeft: '3px solid #10b981' },
        warn: { background: '#fffdf5', color: '#92400e', borderLeft: '3px solid #f59e0b' },
        neutral: { background: '#f8fafc', color: '#475569', borderLeft: '3px solid #94a3b8' },
      };
  const textColor = isDark ? '#f8fafc' : '#0f172a';
  const labelColor = isDark ? '#cbd5e1' : '#475569';
  const dividerColor = isDark ? 'rgba(148, 163, 184, 0.18)' : '#f1f5f9';
  return (
    <div
      style={{
        background: isDark ? 'rgba(15, 23, 42, 0.96)' : '#ffffff',
        border: isDark ? '1px solid rgba(148, 163, 184, 0.28)' : '1px solid #cbd5e1',
        borderRadius: 12,
        boxShadow: isDark ? '0 16px 36px rgba(2, 6, 23, 0.38)' : '0 8px 24px rgba(15, 23, 42, 0.12)',
        minWidth,
        maxWidth,
        overflow: 'hidden',
        fontSize: 12,
      }}
    >
      <div
        style={{
          padding: '8px 11px 6px',
          borderBottom: `1px solid ${dividerColor}`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
        }}
      >
        <strong style={{ color: textColor, fontSize: 12 }}>{title}</strong>
        {badge && (
          <span
            style={{
              ...badgeStyle[badgeTone],
              fontSize: 10.5,
              fontWeight: 600,
              padding: '1px 6px',
              borderRadius: 999,
              whiteSpace: 'nowrap',
            }}
          >
            {badge}
          </span>
        )}
      </div>
      <div style={{ padding: '7px 11px', display: 'flex', flexDirection: 'column', gap: 4 }}>
        {rows.map((r) => (
          <div key={r.label} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 14 }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 6, color: labelColor }}>
              {r.color && (
                <span
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: 2,
                    background: r.color,
                    display: 'inline-block',
                    flexShrink: 0,
                  }}
                />
              )}
              {r.label}
            </span>
            <span
              className="tnum"
              style={{
                color: textColor,
                fontWeight: r.bold ? 700 : 600,
              }}
            >
              {r.value}
            </span>
          </div>
        ))}
      </div>
      {note && (
        <div
          style={{
            ...noteStyle[noteTone],
            padding: '6px 10px 7px 9px',
            fontSize: 11.5,
            lineHeight: 1.65,
          }}
        >
          {note}
        </div>
      )}
      {footer && (
        <div
          style={{
            ...footerStyle[footerTone],
            padding: '6px 11px',
            fontSize: 11.5,
            fontWeight: 600,
          }}
        >
          {footer}
        </div>
      )}
    </div>
  );
}

/**
 * 统一的顶部图例胶囊条：比 Recharts 默认图例更清晰、可展示图形语义（柱/实线/虚线/红点）
 */
export function ChartLegendBar({
  items,
  unitNote,
}: {
  items: { label: string; color: string; kind: 'bar' | 'line' | 'dashed' | 'dot' | 'band' }[];
  unitNote?: string;
}) {
  return (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: '6px 14px',
        marginBottom: 8,
        padding: '6px 10px',
        background: '#f8fafc',
        border: '1px solid #e2e8f0',
        borderRadius: 8,
        fontSize: 11.5,
        color: '#334155',
      }}
    >
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '6px 14px' }}>
        {items.map((it) => (
          <span key={it.label} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            {it.kind === 'bar' && (
              <span style={{ width: 10, height: 10, borderRadius: 2, background: it.color, display: 'inline-block' }} />
            )}
            {it.kind === 'band' && (
              <span
                style={{
                  width: 14,
                  height: 9,
                  borderRadius: 2,
                  background: it.color,
                  border: '1px solid rgba(109,40,217,0.25)',
                  display: 'inline-block',
                }}
              />
            )}
            {it.kind === 'line' && (
              <span
                style={{
                  width: 16,
                  height: 3,
                  borderRadius: 2,
                  background: it.color,
                  display: 'inline-block',
                  position: 'relative',
                }}
              />
            )}
            {it.kind === 'dashed' && (
              <span
                style={{
                  width: 16,
                  height: 0,
                  borderTop: `2.5px dashed ${it.color}`,
                  display: 'inline-block',
                }}
              />
            )}
            {it.kind === 'dot' && (
              <span
                style={{
                  width: 9,
                  height: 9,
                  borderRadius: '50%',
                  background: it.color,
                  border: '1.5px solid #fff',
                  boxShadow: `0 0 0 1px ${it.color}`,
                  display: 'inline-block',
                }}
              />
            )}
            <span>{it.label}</span>
          </span>
        ))}
      </div>
      {unitNote && <span style={{ fontSize: 11, color: '#64748b' }}>{unitNote}</span>}
    </div>
  );
}

export function fmtSignedQty(v: number, unit = '件'): string {
  return `${v >= 0 ? '+' : ''}${fmtNum(v, 0)} ${unit}`;
}

export type TimeGranularity = 'week' | 'month' | 'year';

export const GRANULARITY_LABELS: Record<TimeGranularity, string> = {
  week: '按周',
  month: '按月',
  year: '按年',
};

export const HORIZON_PRESETS: Record<TimeGranularity, { label: string; weeks: number; periods: number }[]> = {
  week: [
    { label: '未来 4 周', weeks: 4, periods: 4 },
    { label: '未来 8 周', weeks: 8, periods: 8 },
    { label: '未来 12 周', weeks: 12, periods: 12 },
    { label: '未来 24 周', weeks: 24, periods: 24 },
  ],
  month: [
    { label: '未来 3 个月', weeks: 14, periods: 3 },
    { label: '未来 6 个月', weeks: 27, periods: 6 },
    { label: '未来 12 个月', weeks: 52, periods: 12 },
  ],
  year: [{ label: '未来 1 年', weeks: 52, periods: 1 }],
};

export function defaultHorizonForGranularity(g: TimeGranularity): number {
  if (g === 'week') return 12;
  if (g === 'month') return 27; // 6 months -> golden ratio 12m history : 6m forecast
  return 52;
}

export interface RawWeeklyPoint {
  week: string;
  phase: 'history' | 'forecast';
  actual?: number | null;
  baseline?: number | null;
  forecast?: number | null;
  capacity?: number | null;
  ciLower?: number | null;
  ciUpper?: number | null;
}

export interface BalancedChartPoint {
  key: string;
  axisLabel: string;
  rangeTitle: string;
  phase: 'history' | 'forecast';
  actual: number | null;
  forecast: number | null;
  /** 仅用于曲线视觉衔接：在最后一个历史点桥接预测起点，保证折线流畅无断层 */
  forecastLine: number | null;
  baseline: number | null;
  baselineLine: number | null;
  capacity: number | null;
  ciLower: number | null;
  ciUpper: number | null;
  band: [number, number] | null;
  eventDelta: number | null;
  gap: number | null;
  loadPct: number | null;
  isOverCap: boolean;
  daysCovered: number;
  /** 较上一周期（历史用实际、预测用预测值）的环比涨跌百分比 */
  momPct: number | null;
  /** 面向前台业务人员的周期解读与建议，避免只给数字 */
  explainNote: string;
}

function daysInCalendarMonth(year: number, month1Based: number): number {
  return new Date(Date.UTC(year, month1Based, 0)).getUTCDate();
}

function buildExplainNote(
  point: BalancedChartPoint,
  momPct: number | null,
  granularity: TimeGranularity,
  regularAvgCap: number,
): string {
  const period = granularity === 'week' ? '本周' : granularity === 'month' ? '本月' : '本期';
  const momText =
    momPct == null
      ? ''
      : `较上期${momPct >= 0 ? '增长' : '回落'} ${Math.abs(momPct).toFixed(1)}%`;

  if (point.phase === 'history') {
    if (momPct == null) return `${period}为区间起点，暂无上期环比；历史实绩按已确认出货统计。`;
    if (momPct >= 8) return `${period}${momText}，处于旺季爬坡/补库阶段；结合库存与在途判断是否能延续。`;
    if (momPct <= -8) return `${period}${momText}，属于淡季回落/去库存阶段；关注是否已触及安全库存。`;
    return `${period}${momText}，出货节奏总体平稳；可作为预测基线与产能匹配的参照。`;
  }

  const isLowCapacity =
    point.capacity != null &&
    regularAvgCap > 0 &&
    point.capacity < regularAvgCap * 0.8;
  const loadOver = point.loadPct != null ? Math.max(0, point.loadPct - 100) : 0;

  if (point.capacity == null) {
    const eventText =
      point.eventDelta != null && Math.abs(point.eventDelta) >= 0.5
        ? `净增减 ${point.eventDelta > 0 ? '+' : ''}${fmtNum(point.eventDelta, 0)}，`
        : '';
    return `预测期${eventText}按备货区间与物料齐套滚动复核。`;
  }

  if (isLowCapacity) {
    const capRatio = Math.round((Number(point.capacity) / regularAvgCap) * 100);
    const overText = point.isOverCap && loadOver > 0 ? `，且需求仍超有效产能 ${loadOver.toFixed(1)}%` : '';
    return `含节假日/有效工作日减少，产能仅为常规均值的 ${capRatio}%${overText}；建议提前至前月备库并锁定关键物料。`;
  }
  if (point.isOverCap) {
    const overPct = loadOver > 0 ? loadOver.toFixed(1) : '—';
    return `需求超有效产能 ${overPct}%，建议前置备货、评估加班/外协或调整交付承诺。`;
  }
  if (point.gap != null && point.gap > 0) {
    return `有效产能富余 ${fmtNum(point.gap, 0)} 件，可承接提前备库或插单${momText ? `；${momText}` : ''}。`;
  }
  return `需求与有效产能基本匹配${momText ? `（${momText}）` : ''}；建议按周滚动复核事件与物料齐套。`;
}

function decorateBusinessFields(
  points: BalancedChartPoint[],
  granularity: TimeGranularity,
): BalancedChartPoint[] {
  const forecastCaps = points
    .filter((p) => p.phase === 'forecast' && p.capacity != null && p.capacity > 0)
    .map((p) => Number(p.capacity));
  const avgCap = forecastCaps.length
    ? forecastCaps.reduce((sum, cap) => sum + cap, 0) / forecastCaps.length
    : 0;
  const regularCaps = forecastCaps.filter((cap) => cap >= avgCap * 0.5);
  const regularAvgCap = regularCaps.length
    ? regularCaps.reduce((sum, cap) => sum + cap, 0) / regularCaps.length
    : avgCap;

  return points.map((point, idx) => {
    const prev = points[idx - 1];
    const curr = point.phase === 'history' ? point.actual : point.forecast;
    const prevValue = prev ? (prev.phase === 'history' ? prev.actual : prev.forecast) : null;
    const momPct =
      curr != null && prevValue != null && prevValue !== 0
        ? Math.round(((curr - prevValue) / prevValue) * 1000) / 10
        : null;
    return {
      ...point,
      momPct,
      explainNote: buildExplainNote(point, momPct, granularity, regularAvgCap),
    };
  });
}

/**
 * 将周序列按「按周 / 按月（精确按日历天分摊，消除5周一月失真）/ 按年」聚合，
 * 并自动匹配黄金视觉比例（历史占约 55%~68%，预测占约 32%~45%）与历史→预测平滑桥接点。
 * `historyMonthsOverride` 可按页面单独收窄历史窗口（如经营总览默认只保留最近 6 个月）。
 */
export function buildBalancedTimeSeries(
  rawPoints: RawWeeklyPoint[],
  granularity: TimeGranularity,
  horizonWeeks: number,
  historyMonthsOverride?: number
): BalancedChartPoint[] {
  const histRaw = rawPoints.filter((p) => p.phase === 'history');
  const fcRaw = rawPoints.filter((p) => p.phase === 'forecast');

  const finalize = (pts: BalancedChartPoint[]): BalancedChartPoint[] => {
    const firstFcIdx = pts.findIndex((p) => p.phase === 'forecast');
    if (firstFcIdx > 0 && granularity !== 'year') {
      const prev = pts[firstFcIdx - 1];
      if (prev.actual != null) {
        prev.forecastLine = prev.actual;
        prev.baselineLine = prev.actual;
      }
    }
    return pts;
  };

  if (granularity === 'week') {
    const fcSlice = fcRaw.slice(0, horizonWeeks);
    // 黄金比例窗口：预测 4w→配 8w 历史；8w→配 16w；12w→配 20w；24w→配 28w
    const histKeep = Math.min(histRaw.length, Math.max(8, Math.min(32, Math.round(fcSlice.length * 1.65))));
    const histSlice = histRaw.slice(-histKeep);
    const combined = [...histSlice, ...fcSlice];
    const axisLabels = buildWeekAxisLabels(combined.map((p) => p.week));
    return decorateBusinessFields(
      finalize(
        combined.map((pt, idx) => {
          const isFc = pt.phase === 'forecast';
          const act = !isFc && pt.actual != null ? Math.round(pt.actual) : null;
          const fc = isFc && pt.forecast != null ? Math.round(pt.forecast) : null;
          const base = isFc && pt.baseline != null ? Math.round(pt.baseline) : null;
          const cap = isFc && pt.capacity != null ? Math.round(pt.capacity) : null;
          const lo = isFc && pt.ciLower != null ? Math.round(pt.ciLower) : null;
          const hi = isFc && pt.ciUpper != null ? Math.round(pt.ciUpper) : null;
          const gap = isFc && fc != null && cap != null ? cap - fc : null;
          const loadPct = isFc && fc != null && cap != null && cap > 0 ? Math.round((fc / cap) * 1000) / 10 : null;
          return {
            key: `${pt.phase}:${pt.week}`,
            axisLabel: axisLabels[idx] || pt.week.slice(5),
            rangeTitle: formatWeekRange(pt.week),
            phase: pt.phase,
            actual: act,
            forecast: fc,
            forecastLine: fc,
            baseline: base,
            baselineLine: base,
            capacity: cap,
            ciLower: lo,
            ciUpper: hi,
            band: isFc && lo != null && hi != null ? [lo, hi] : null,
            eventDelta: isFc && fc != null && base != null ? fc - base : null,
            gap,
            loadPct,
            isOverCap: Boolean(isFc && fc != null && cap != null && fc > cap),
            daysCovered: 7,
            momPct: null,
            explainNote: '',
          };
        })
      ),
      granularity
    );
  }

  if (granularity === 'year') {
    const hist52 = histRaw.slice(-52);
    const fc52 = fcRaw.slice(0, 52);
    const fcScale = fc52.length > 0 && fc52.length < 52 ? 52 / fc52.length : 1;
    const histAct = Math.round(hist52.reduce((s, p) => s + (p.actual || 0), 0));
    const fcTot = Math.round(fc52.reduce((s, p) => s + (p.forecast || 0), 0) * fcScale);
    const fcBase = Math.round(fc52.reduce((s, p) => s + (p.baseline || 0), 0) * fcScale);
    const fcCap = fc52.some((p) => p.capacity != null) ? Math.round(fc52.reduce((s, p) => s + (p.capacity || 0), 0) * fcScale) : null;
    const fcLo = fc52.some((p) => p.ciLower != null) ? Math.round(fc52.reduce((s, p) => s + (p.ciLower || 0), 0) * fcScale) : null;
    const fcHi = fc52.some((p) => p.ciUpper != null) ? Math.round(fc52.reduce((s, p) => s + (p.ciUpper || 0), 0) * fcScale) : null;
    const histEndYear = hist52[hist52.length - 1]?.week.slice(0, 4) || '历史';
    const fcEndYear = fc52[fc52.length - 1]?.week.slice(0, 4) || '未来';
    const gap = fcCap != null ? fcCap - fcTot : null;
    const loadPct = fcCap != null && fcCap > 0 ? Math.round((fcTot / fcCap) * 1000) / 10 : null;
    return decorateBusinessFields([
      {
        key: 'history:year',
        axisLabel: `${histEndYear} 近一年实绩`,
        rangeTitle: `近 ${hist52.length} 周年度实际出货合计`,
        phase: 'history',
        actual: histAct,
        forecast: null,
        forecastLine: null,
        baseline: null,
        baselineLine: null,
        capacity: null,
        ciLower: null,
        ciUpper: null,
        band: null,
        eventDelta: null,
        gap: null,
        loadPct: null,
        isOverCap: false,
        daysCovered: hist52.length * 7,
        momPct: null,
        explainNote: '',
      },
      {
        key: 'forecast:year',
        axisLabel: `${fcEndYear} 未来一年预测`,
        rangeTitle: `未来 ${fc52.length} 周年度预测合计`,
        phase: 'forecast',
        actual: null,
        forecast: fcTot,
        forecastLine: fcTot,
        baseline: fcBase,
        baselineLine: fcBase,
        capacity: fcCap,
        ciLower: fcLo,
        ciUpper: fcHi,
        band: fcLo != null && fcHi != null ? [fcLo, fcHi] : null,
        eventDelta: fcTot - fcBase,
        gap,
        loadPct,
        isOverCap: Boolean(fcCap != null && fcTot > fcCap),
        daysCovered: fc52.length * 7,
        momPct: null,
        explainNote: '',
      },
    ], granularity);
  }

  // granularity === 'month'：精确按日历天分摊每周 7 天到对应自然月，彻底消除 5-周一月虚高
  const targetFcMonths = HORIZON_PRESETS.month.find((x) => x.weeks === horizonWeeks)?.periods ?? Math.max(3, Math.round(horizonWeeks / 4.35));
  const aggregatePhaseMonthly = (list: RawWeeklyPoint[], phase: 'history' | 'forecast') => {
    const buckets = new Map<
      string,
      { ym: string; days: number; actual: number; baseline: number; forecast: number; capacity: number; hasCap: boolean; ciLower: number; ciUpper: number; hasBand: boolean }
    >();
    for (const pt of list) {
      const m = pt.week.match(/^(\d{4})-(\d{2})-(\d{2})/);
      if (!m) continue;
      const baseMs = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
      for (let d = 0; d < 7; d++) {
        const dt = new Date(baseMs + d * 86400000);
        const ym = `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, '0')}`;
        const b = buckets.get(ym) || {
          ym,
          days: 0,
          actual: 0,
          baseline: 0,
          forecast: 0,
          capacity: 0,
          hasCap: false,
          ciLower: 0,
          ciUpper: 0,
          hasBand: false,
        };
        b.days += 1;
        b.actual += (pt.actual || 0) / 7;
        b.baseline += (pt.baseline || 0) / 7;
        b.forecast += (pt.forecast || 0) / 7;
        if (pt.capacity != null) {
          b.capacity += pt.capacity / 7;
          b.hasCap = true;
        }
        if (pt.ciLower != null && pt.ciUpper != null) {
          b.ciLower += pt.ciLower / 7;
          b.ciUpper += pt.ciUpper / 7;
          b.hasBand = true;
        }
        buckets.set(ym, b);
      }
    }
    return Array.from(buckets.values())
      .filter((b) => b.days >= 12)
      .sort((a, b) => a.ym.localeCompare(b.ym))
      .map((b) => {
        const [yy, mm] = b.ym.split('-').map(Number);
        const fullDays = daysInCalendarMonth(yy, mm);
        const scale = b.days < fullDays ? fullDays / b.days : 1;
        const isFc = phase === 'forecast';
        const act = !isFc ? Math.round(b.actual * scale) : null;
        const fc = isFc ? Math.round(b.forecast * scale) : null;
        const base = isFc ? Math.round(b.baseline * scale) : null;
        const cap = isFc && b.hasCap ? Math.round(b.capacity * scale) : null;
        const lo = isFc && b.hasBand ? Math.round(b.ciLower * scale) : null;
        const hi = isFc && b.hasBand ? Math.round(b.ciUpper * scale) : null;
        const gap = isFc && fc != null && cap != null ? cap - fc : null;
        const loadPct = isFc && fc != null && cap != null && cap > 0 ? Math.round((fc / cap) * 1000) / 10 : null;
        return {
          key: `${phase}:${b.ym}`,
          axisLabel: `${String(yy).slice(2)}/${String(mm).padStart(2, '0')}`,
          rangeTitle: `${yy}年${String(mm).padStart(2, '0')}月（按标准自然月口径）`,
          phase,
          actual: act,
          forecast: fc,
          forecastLine: fc,
          baseline: base,
          baselineLine: base,
          capacity: cap,
          ciLower: lo,
          ciUpper: hi,
          band: isFc && lo != null && hi != null ? ([lo, hi] as [number, number]) : null,
          eventDelta: isFc && fc != null && base != null ? fc - base : null,
          gap,
          loadPct,
          isOverCap: Boolean(isFc && fc != null && cap != null && fc > cap),
          daysCovered: fullDays,
          momPct: null,
          explainNote: '',
        };
      });
  };

  const histMonthsAll = aggregatePhaseMonthly(histRaw, 'history');
  const fcMonthsAll = aggregatePhaseMonthly(fcRaw, 'forecast').slice(0, targetFcMonths);
  // 现代决策视图：经营总览按月默认只取最近 6 个月历史；其他页面沿用黄金比例
  const histKeepMonths = historyMonthsOverride ?? (targetFcMonths <= 3 ? 9 : 12);
  const histMonths = histMonthsAll.slice(-histKeepMonths);

  return decorateBusinessFields(finalize([...histMonths, ...fcMonthsAll]), granularity);
}
