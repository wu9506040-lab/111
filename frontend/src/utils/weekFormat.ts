/**
 * 统一 ISO 周次与日期区间格式化工具（经营总览 & 销售预测共用）。
 * 彻底消除“11-30 周”等不规范表达。
 */

function parseIsoDate(iso: string): Date | null {
  if (!iso || iso.length < 10) return null;
  const parts = iso.slice(0, 10).split('-').map(Number);
  if (parts.length !== 3 || parts.some((n) => !Number.isFinite(n))) return null;
  return new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
}

export function getIsoWeekInfo(iso: string): { isoYear: number; isoWeek: number } | null {
  const d = parseIsoDate(iso);
  if (!d) return null;
  const dayNum = d.getUTCDay() || 7;
  d.setUTCDate(d.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(d.getUTCFullYear(), 0, 1));
  const isoWeek = Math.ceil((((d.getTime() - yearStart.getTime()) / 86400000) + 1) / 7);
  return { isoYear: d.getUTCFullYear(), isoWeek };
}

function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

export function formatWeekCode(iso: string, baseYear = 2026): string {
  const info = getIsoWeekInfo(iso);
  if (!info) return iso.slice(5);
  const wk = `W${pad2(info.isoWeek)}`;
  return info.isoYear !== baseYear ? `${String(info.isoYear).slice(-2)}${wk}` : wk;
}

/** X 轴周刻度：W49 11/30，跨年 27W01 01/04 */
export function formatWeekAxis(iso: string, baseYear = 2026): string {
  const d = parseIsoDate(iso);
  if (!d) return iso || '—';
  const mmdd = `${pad2(d.getUTCMonth() + 1)}/${pad2(d.getUTCDate())}`;
  return `${formatWeekCode(iso, baseYear)} ${mmdd}`;
}

/** 月粒度刻度：2026-11 / 2026-12 / 2027-01 */
export function formatMonthAxis(ymOrIso: string): string {
  if (!ymOrIso) return '—';
  return ymOrIso.slice(0, 7);
}

/** 周区间短标签：W49（11/30–12/06） */
export function formatWeekRange(iso: string, baseYear = 2026): string {
  const start = parseIsoDate(iso);
  if (!start) return iso || '—';
  const end = new Date(start.getTime() + 6 * 86400000);
  const sStr = `${pad2(start.getUTCMonth() + 1)}/${pad2(start.getUTCDate())}`;
  const eStr = `${pad2(end.getUTCMonth() + 1)}/${pad2(end.getUTCDate())}`;
  return `${formatWeekCode(iso, baseYear)}（${sStr}–${eStr}）`;
}

/** Tooltip 完整标题：W49（11/30–12/06）· 历史实绩 / W50（12/07–12/13）· 当周/预测起点 */
export function formatWeekTooltipTitle(
  iso: string,
  phase: 'history' | 'forecast',
  anchorWeek: string,
  granularity: 'week' | 'month' = 'week',
  futureSuffix = '未来预测',
): string {
  const baseYear = anchorWeek ? Number(anchorWeek.slice(0, 4)) || 2026 : 2026;
  if (granularity === 'month') {
    const ym = formatMonthAxis(iso);
    return `${ym} · ${phase === 'history' ? '历史实绩' : futureSuffix}`;
  }
  const range = formatWeekRange(iso, baseYear);
  if (anchorWeek && iso.slice(0, 10) === anchorWeek.slice(0, 10)) {
    return `${range} · 当周/预测起点`;
  }
  return `${range} · ${phase === 'history' ? '历史实绩' : futureSuffix}`;
}
