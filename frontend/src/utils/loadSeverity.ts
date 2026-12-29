/**
 * Single Source of Truth for Production Line Load Severity & Percentage Formatting (Wave 65 / #142).
 * Eliminates same-screen traffic-light contradictions (e.g., L12=91% yellow vs red).
 *
 * Canonical thresholds:
 *   > 100%       -> 超负荷 (danger / red)
 *   90% - 100%   -> 紧平衡 (warn / amber)
 *   75% - 89.9%  -> 正常   (ok / blue-green)
 *   < 75%        -> 充裕   (idle / emerald)
 */

export type LoadSeverityLevel = 'overload' | 'tight' | 'normal' | 'abundant';

export interface LoadSeverityInfo {
  level: LoadSeverityLevel;
  label: string;
  pillClass: 'pill-err' | 'pill-warn' | 'pill-ok' | 'pill-info';
  color: string;
  bgColor: string;
  borderColor: string;
}

export function getLoadSeverity(pct: number): LoadSeverityInfo {
  const v = Number.isFinite(pct) ? pct : 0;
  if (v > 100) {
    return {
      level: 'overload',
      label: '超负荷',
      pillClass: 'pill-err',
      color: '#b91c1c',
      bgColor: '#fef2f2',
      borderColor: '#fecaca',
    };
  }
  if (v >= 90) {
    return {
      level: 'tight',
      label: '紧平衡',
      pillClass: 'pill-warn',
      color: '#b45309',
      bgColor: '#fffbeb',
      borderColor: '#fde68a',
    };
  }
  if (v >= 75) {
    return {
      level: 'normal',
      label: '正常',
      pillClass: 'pill-ok',
      color: '#15803d',
      bgColor: '#f0fdf4',
      borderColor: '#bbf7d0',
    };
  }
  return {
    level: 'abundant',
    label: '充裕',
    pillClass: 'pill-info',
    color: '#1d4ed8',
    bgColor: '#eff6ff',
    borderColor: '#bfdbfe',
  };
}

/** Unified 1-decimal percentage formatting so headline KPI and progress bar never disagree. */
export function formatPct1(pct: number): string {
  if (!Number.isFinite(pct)) return '0.0%';
  return `${pct.toFixed(1)}%`;
}
