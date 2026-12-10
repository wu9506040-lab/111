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
  footer,
  footerTone = 'neutral',
}: {
  title: string;
  badge?: string;
  badgeTone?: 'history' | 'forecast' | 'risk' | 'ok' | 'neutral';
  rows: TooltipRow[];
  footer?: string;
  footerTone?: 'risk' | 'ok' | 'warn' | 'neutral';
}) {
  const badgeStyle: Record<string, React.CSSProperties> = {
    history: { background: '#f1f5f9', color: '#475569', border: '1px solid #cbd5e1' },
    forecast: { background: '#f5f3ff', color: '#6d28d9', border: '1px solid #ddd6fe' },
    risk: { background: '#fef2f2', color: '#b91c1c', border: '1px solid #fecaca' },
    ok: { background: '#ecfdf5', color: '#047857', border: '1px solid #a7f3d0' },
    neutral: { background: '#f8fafc', color: '#475569', border: '1px solid #e2e8f0' },
  };
  const footerStyle: Record<string, React.CSSProperties> = {
    risk: { background: '#fef2f2', color: '#b91c1c', borderTop: '1px solid #fecaca' },
    ok: { background: '#ecfdf5', color: '#047857', borderTop: '1px solid #a7f3d0' },
    warn: { background: '#fffbeb', color: '#92400e', borderTop: '1px solid #fde68a' },
    neutral: { background: '#f8fafc', color: '#475569', borderTop: '1px solid #e2e8f0' },
  };
  return (
    <div
      style={{
        background: '#ffffff',
        border: '1px solid #cbd5e1',
        borderRadius: 10,
        boxShadow: '0 8px 24px rgba(15, 23, 42, 0.12)',
        minWidth: 210,
        overflow: 'hidden',
        fontSize: 12,
      }}
    >
      <div
        style={{
          padding: '8px 11px 6px',
          borderBottom: '1px solid #f1f5f9',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
        }}
      >
        <strong style={{ color: '#0f172a', fontSize: 12 }}>{title}</strong>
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
            <span style={{ display: 'flex', alignItems: 'center', gap: 6, color: '#475569' }}>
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
                color: '#0f172a',
                fontWeight: r.bold ? 700 : 600,
              }}
            >
              {r.value}
            </span>
          </div>
        ))}
      </div>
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
