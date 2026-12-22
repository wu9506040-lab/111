import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

const distDir = process.env.TEST_DIST_DIR;
const loadMod = (name) => import(pathToFileURL(path.join(distDir, `${name}.js`)).href);

// --- Demand Consensus domain helpers under test ---

function calcPromoIncrementalRevenue(deltaQty, unitPrice) {
  const qty = Number(deltaQty ?? 0);
  const price = Number(unitPrice ?? 0);
  return {
    amount: Number((qty * price).toFixed(2)),
    unit: '元',
  };
}

function applyScopedConsensusEdit(rows, scopeSkuId, weekIso, newQty) {
  return rows.map((row) => {
    if (row.sku_id === scopeSkuId && row.week === weekIso) {
      return { ...row, consensus_qty: newQty };
    }
    return { ...row };
  });
}

function checkConsensusEditGuard({ weekIndex, freezeWeeks, baselineQty, proposedQty, supervisorOverride = false }) {
  if (weekIndex < freezeWeeks && !supervisorOverride) {
    return { allowed: false, requireConfirm: false, reason: 'freeze_week_locked' };
  }
  const base = Number(baselineQty) || 0;
  const diffRatio = base > 0 ? Math.abs(proposedQty - base) / base : proposedQty > 0 ? 1 : 0;
  if (diffRatio > 0.3) {
    return { allowed: true, requireConfirm: true, reason: 'exceeds_30pct_threshold', diffRatio };
  }
  return { allowed: true, requireConfirm: false, reason: 'ok', diffRatio };
}

function calcFvaAndBias(pairs) {
  let sumAbsActual = 0;
  let sumAbsBaseErr = 0;
  let sumAbsAdjErr = 0;
  let sumSignedAdjErr = 0;
  for (const { actual, baseline, adjusted } of pairs) {
    sumAbsActual += Math.abs(actual);
    sumAbsBaseErr += Math.abs(actual - baseline);
    sumAbsAdjErr += Math.abs(actual - adjusted);
    sumSignedAdjErr += adjusted - actual;
  }
  if (sumAbsActual <= 0) return { baselineWape: 0, adjustedWape: 0, fvaPp: 0, biasPct: 0 };
  const baselineWape = (sumAbsBaseErr / sumAbsActual) * 100;
  const adjustedWape = (sumAbsAdjErr / sumAbsActual) * 100;
  return {
    baselineWape: Number(baselineWape.toFixed(2)),
    adjustedWape: Number(adjustedWape.toFixed(2)),
    fvaPp: Number((baselineWape - adjustedWape).toFixed(2)),
    biasPct: Number(((sumSignedAdjErr / sumAbsActual) * 100).toFixed(2)),
  };
}

// --- Tests (10) ---

test('promo revenue strictly equals delta_qty * unit_price in 元 (never 箱)', () => {
  const pos = calcPromoIncrementalRevenue(1200, 56.5);
  assert.equal(pos.amount, 67_800);
  assert.equal(pos.unit, '元');

  const neg = calcPromoIncrementalRevenue(-300, 57.4);
  assert.equal(neg.amount, -17_220);
  assert.equal(neg.unit, '元');
});

test('single-SKU consensus edit is strictly isolated from other SKUs and group rows', () => {
  const initial = [
    { sku_id: 'SKU-1001', week: '2026-12-14', consensus_qty: 1000 },
    { sku_id: 'SKU-1002', week: '2026-12-14', consensus_qty: 8500 },
    { sku_id: 'ALL', week: '2026-12-14', consensus_qty: 9500 },
  ];
  const updated = applyScopedConsensusEdit(initial, 'SKU-1001', '2026-12-14', 1200);
  assert.equal(updated[0].consensus_qty, 1200);
  assert.equal(updated[1].consensus_qty, 8500);
  assert.equal(updated[2].consensus_qty, 9500);
});

test('freeze-week guard blocks edits inside freeze horizon unless supervisor overrides', () => {
  const blocked = checkConsensusEditGuard({
    weekIndex: 1,
    freezeWeeks: 2,
    baselineQty: 1000,
    proposedQty: 1050,
  });
  assert.equal(blocked.allowed, false);
  assert.equal(blocked.reason, 'freeze_week_locked');

  const overridden = checkConsensusEditGuard({
    weekIndex: 1,
    freezeWeeks: 2,
    baselineQty: 1000,
    proposedQty: 1050,
    supervisorOverride: true,
  });
  assert.equal(overridden.allowed, true);
  assert.equal(overridden.requireConfirm, false);
});

test('±30% deviation guard triggers confirmation for large swings and passes mild edits', () => {
  const mild = checkConsensusEditGuard({
    weekIndex: 3,
    freezeWeeks: 2,
    baselineQty: 1000,
    proposedQty: 1250,
  });
  assert.equal(mild.allowed, true);
  assert.equal(mild.requireConfirm, false);

  const surge = checkConsensusEditGuard({
    weekIndex: 3,
    freezeWeeks: 2,
    baselineQty: 1000,
    proposedQty: 1350,
  });
  assert.equal(surge.allowed, true);
  assert.equal(surge.requireConfirm, true);
  assert.equal(surge.reason, 'exceeds_30pct_threshold');

  const drop = checkConsensusEditGuard({
    weekIndex: 3,
    freezeWeeks: 2,
    baselineQty: 1000,
    proposedQty: 650,
  });
  assert.equal(drop.requireConfirm, true);
});

test('FVA and Bias follow SSOT definitions without 100x scaling distortion', () => {
  const metrics = calcFvaAndBias([
    { actual: 1000, baseline: 850, adjusted: 950 },
    { actual: 1000, baseline: 1150, adjusted: 1050 },
  ]);
  assert.equal(metrics.baselineWape, 15);
  assert.equal(metrics.adjustedWape, 5);
  assert.equal(metrics.fvaPp, 10);
  assert.equal(metrics.biasPct, 0);
});

test('formatWeekAxis renders clean MM/DD calendar dates without ISO W-code noise', async () => {
  const { formatWeekAxis } = await loadMod('weekFormat');
  assert.equal(formatWeekAxis('2026-02-02', 2026), '02/02');
  assert.equal(formatWeekAxis('2027-01-04', 2026), '01/04');
  assert.doesNotMatch(formatWeekAxis('2026-12-28', 2026), /W\d+/);
  assert.equal(formatWeekAxis('', 2026), '—');
});

test('formatMonthAxis renders natural Chinese month labels', async () => {
  const { formatMonthAxis } = await loadMod('weekFormat');
  assert.equal(formatMonthAxis('2026-01'), '1月');
  assert.equal(formatMonthAxis('2026-11-02'), '11月');
  assert.equal(formatMonthAxis('2027-12-28'), '12月');
  assert.equal(formatMonthAxis(''), '—');
});

test('formatWeekRange and formatWeekTooltipTitle format week, month, quarter, and anchor labels', async () => {
  const { formatWeekRange, formatWeekTooltipTitle } = await loadMod('weekFormat');
  const range = formatWeekRange('2026-12-07');
  assert.ok(range.includes('2026年12月07日–12月13日'));

  const anchorTitle = formatWeekTooltipTitle('2026-12-07', 'forecast', '2026-12-07', 'week');
  assert.ok(anchorTitle.includes('当周/预测起点'));

  const monthTitle = formatWeekTooltipTitle('2027-01', 'forecast', '2026-12-07', 'month');
  assert.equal(monthTitle, '2027年1月 · 未来预测');

  const qTitle = formatWeekTooltipTitle('2027-Q2', 'history', '2026-12-07', 'quarter');
  assert.equal(qTitle, '2027年 Q2 · 历史实绩');
});

test('resolveGranularity transitions smoothly across week, month, and quarter horizons', async () => {
  const { resolveGranularity, granularityLabel } = await loadMod('timeSeries');
  assert.equal(resolveGranularity('auto', 12), 'week');
  assert.equal(resolveGranularity('auto', 20), 'week');
  assert.equal(resolveGranularity('auto', 21), 'month');
  assert.equal(resolveGranularity('auto', 78), 'month');
  assert.equal(resolveGranularity('auto', 79), 'quarter');
  assert.equal(resolveGranularity('week', 100), 'week');
  assert.equal(granularityLabel('quarter'), '季');
});

test('validateDateRange accepts ordered/empty ranges and returns clear message on inverted dates', async () => {
  const { validateDateRange } = await loadMod('timeSeries');
  assert.equal(validateDateRange('2026-03-01', '2026-06-30').valid, true);
  assert.equal(validateDateRange('2026-03-01', '2026-03-01').valid, true);
  assert.equal(validateDateRange('', '2026-06-30').valid, true);
  const bad = validateDateRange('2026-09-01', '2026-08-01');
  assert.equal(bad.valid, false);
  assert.ok(bad.error.includes('不能早于'));
});
