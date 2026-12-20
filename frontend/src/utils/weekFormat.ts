/**
 * 统一自然日历与周次区间格式化工具（经营总览 / 需求预测 / S&OP / APS 共用）。
 * - 主图 X 轴统一采用自然日历（MM/DD、M月、Q#）+ 双层四位年份，不再堆砌反直觉 ISO W 码；
 * - 悬停 Tooltip 与详情页展示完整四位年份 + 起止自然日 + 中文周次（如 2026年02月02日–02月08日（第6周））。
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
  return info.isoYear !== baseYear ? `${info.isoYear}-${wk}` : wk;
}

/** X 轴周刻度：统一自然日历 MM/DD（年份由双层轴第二行标注，彻底告别 W01 12/29 与 27W05） */
export function formatWeekAxis(iso: string, _baseYear = 2026): string {
  const d = parseIsoDate(iso);
  if (!d) return iso || '—';
  return `${pad2(d.getUTCMonth() + 1)}/${pad2(d.getUTCDate())}`;
}

/** 月粒度刻度：自然中文月（年份由双层轴第二行标注） */
export function formatMonthAxis(ymOrIso: string): string {
  if (!ymOrIso) return '—';
  const m = /^\d{4}-(\d{2})/.exec(ymOrIso);
  if (m) return `${Number(m[1])}月`;
  return ymOrIso.slice(0, 7);
}

/** 周区间业务可读标签：2026年11月30日–12月06日（第49周） */
export function formatWeekRange(iso: string, _baseYear = 2026): string {
  const start = parseIsoDate(iso);
  if (!start) return iso || '—';
  const end = new Date(start.getTime() + 6 * 86400000);
  const sYear = start.getUTCFullYear();
  const eYear = end.getUTCFullYear();
  const sStr = `${sYear}年${pad2(start.getUTCMonth() + 1)}月${pad2(start.getUTCDate())}日`;
  const eStr = eYear !== sYear
    ? `${eYear}年${pad2(end.getUTCMonth() + 1)}月${pad2(end.getUTCDate())}日`
    : `${pad2(end.getUTCMonth() + 1)}月${pad2(end.getUTCDate())}日`;
  const info = getIsoWeekInfo(iso);
  const wkNote = info ? `（${info.isoYear}年第${info.isoWeek}周）` : '';
  return `${sStr}–${eStr}${wkNote}`;
}

/** Tooltip 完整标题：2026年12月07日–12月13日（当周/预测起点） / 2027年01月 · 未来预测 */
export function formatWeekTooltipTitle(
  iso: string,
  phase: 'history' | 'forecast',
  anchorWeek: string,
  granularity: 'week' | 'month' | 'quarter' = 'week',
  futureSuffix = '未来预测',
): string {
  if (granularity === 'quarter') {
    const qm = /^(\d{4})-?Q([1-4])/.exec(iso);
    const qLabel = qm ? `${qm[1]}年 Q${qm[2]}` : iso;
    return `${qLabel} · ${phase === 'history' ? '历史实绩' : futureSuffix}`;
  }
  if (granularity === 'month') {
    const mm = /^(\d{4})-(\d{2})/.exec(iso);
    const ym = mm ? `${mm[1]}年${Number(mm[2])}月` : iso.slice(0, 7);
    return `${ym} · ${phase === 'history' ? '历史实绩' : futureSuffix}`;
  }
  const range = formatWeekRange(iso);
  if (anchorWeek && iso.slice(0, 10) === anchorWeek.slice(0, 10)) {
    return `${range} · 当周/预测起点`;
  }
  return `${range} · ${phase === 'history' ? '历史实绩' : futureSuffix}`;
}
