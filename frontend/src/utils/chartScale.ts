/**
 * Nice Scale Domain & Axis Tick Formatters (Wave 65 / #099, #141, #143).
 * Eliminates ugly decimal Recharts ticks like 5.14 / 10.29 / 15.43 / 20.57
 * and provides compact Chinese quantity axis labels (万 / 千).
 */

export interface NiceScaleResult {
  domain: [number, number];
  ticks: number[];
  step: number;
}

const NICE_MULTIPLIERS = [1, 2, 2.5, 5, 10];

export function calcNiceDomain(
  maxVal: number,
  options?: { minVal?: number; tickCount?: number; includeZero?: boolean },
): NiceScaleResult {
  const includeZero = options?.includeZero ?? true;
  const tickCount = Math.max(3, Math.min(8, options?.tickCount ?? 5));
  const rawMax = Number.isFinite(maxVal) && maxVal > 0 ? maxVal : 10;
  const rawMin = includeZero ? 0 : (Number.isFinite(options?.minVal) ? (options?.minVal ?? 0) : 0);

  const range = Math.max(rawMax - rawMin, 1e-6);
  const roughStep = range / (tickCount - 1);
  const exponent = Math.floor(Math.log10(roughStep));
  const magnitude = Math.pow(10, exponent);
  const residual = roughStep / magnitude;

  let niceMult = NICE_MULTIPLIERS[NICE_MULTIPLIERS.length - 1];
  for (const m of NICE_MULTIPLIERS) {
    if (residual <= m + 1e-9) {
      niceMult = m;
      break;
    }
  }
  const step = niceMult * magnitude;
  const niceMin = includeZero ? 0 : Math.floor(rawMin / step) * step;
  const niceMax = Math.ceil(rawMax / step) * step;

  const ticks: number[] = [];
  for (let v = niceMin; v <= niceMax + step * 1e-6; v += step) {
    ticks.push(Number(v.toFixed(6)));
  }

  return { domain: [niceMin, niceMax], ticks, step };
}

export function formatQtyAxis(val: number): string {
  if (!Number.isFinite(val)) return '0';
  const abs = Math.abs(val);
  if (abs === 0) return '0';
  if (abs >= 10000) {
    const w = val / 10000;
    return `${Number.isInteger(w) ? w.toFixed(0) : w.toFixed(1)}万`;
  }
  if (abs >= 1000) {
    const k = val / 1000;
    return `${Number.isInteger(k) ? k.toFixed(0) : k.toFixed(1)}千`;
  }
  return Number.isInteger(val) ? String(val) : val.toFixed(1);
}
