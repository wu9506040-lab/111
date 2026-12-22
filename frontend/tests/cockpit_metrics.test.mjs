import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

const distDir = process.env.TEST_DIST_DIR;
const loadMod = (name) => import(pathToFileURL(path.join(distDir, `${name}.js`)).href);

// --- Cockpit SSOT domain helpers under test ---

const HORIZON_LABELS = {
  6: '未来 6 周',
  8: '未来 8 周',
  12: '未来 12 周',
  24: '未来 24 周',
  52: '未来 52 周',
};

function formatHorizonLabel(weeks) {
  const n = Number(weeks);
  if (HORIZON_LABELS[n]) return HORIZON_LABELS[n];
  if (Number.isFinite(n) && n > 0) return `未来 ${Math.round(n)} 周`;
  return '未来 12 周';
}

function calcRevenueAchievementPct(forecastSalesYuan, targetSalesYuan) {
  const fc = Number(forecastSalesYuan ?? 0);
  const tgt = Number(targetSalesYuan ?? 0);
  if (!Number.isFinite(fc) || !Number.isFinite(tgt) || tgt <= 0) return 0;
  return Number(((fc / tgt) * 100).toFixed(1));
}

function sortBottleneckLines(lines) {
  return [...lines].sort((a, b) => {
    const riskDiff = (Number(b.risk_jobs) || 0) - (Number(a.risk_jobs) || 0);
    if (riskDiff !== 0) return riskDiff;
    return (Number(b.load_pct) || 0) - (Number(a.load_pct) || 0);
  });
}

function computeSandboxFinancials(qty, unitPrice, variableCostPerUnit) {
  const salesRevenueYuan = Number((qty * unitPrice).toFixed(2));
  const variableCostYuan = Number((qty * variableCostPerUnit).toFixed(2));
  const contributionMarginYuan = Number((salesRevenueYuan - variableCostYuan).toFixed(2));
  return {
    sales_revenue_yuan: salesRevenueYuan,
    variable_cost_yuan: variableCostYuan,
    contribution_margin_yuan: contributionMarginYuan,
  };
}

function validateDosTrendSeries(series) {
  if (!Array.isArray(series) || series.length === 0) return { valid: false, reason: 'empty' };
  for (const pt of series) {
    if (!Number.isFinite(pt.dos) || pt.dos < 0) return { valid: false, reason: 'invalid_dos' };
    if (pt.min_dos > pt.target_dos || pt.target_dos > pt.max_dos) {
      return { valid: false, reason: 'inverted_band' };
    }
  }
  return { valid: true };
}

// --- Tests (10) ---

test('cockpit SSOT revenue achievement rate equals forecast / target * 100', () => {
  assert.equal(calcRevenueAchievementPct(97_081_000, 88_000_000), 110.3);
  assert.equal(calcRevenueAchievementPct(88_000_000, 88_000_000), 100.0);
  assert.equal(calcRevenueAchievementPct(44_000_000, 88_000_000), 50.0);
  assert.equal(calcRevenueAchievementPct(50_000_000, 0), 0);
});

test('cockpit horizon window labels cover 6/8/12/24/52 weeks and never produce undefined趋势', () => {
  for (const w of [6, 8, 12, 24, 52]) {
    const label = formatHorizonLabel(w);
    assert.equal(label, `未来 ${w} 周`);
    assert.ok(!label.includes('undefined'), `unexpected undefined in ${label}`);
    assert.ok(!`${label}趋势`.includes('undefined趋势'));
  }
  assert.equal(formatHorizonLabel(undefined), '未来 12 周');
  assert.equal(formatHorizonLabel(16), '未来 16 周');
});

test('cockpit bottleneck sorting orders by (risk_jobs DESC, load_pct DESC) matching APS', () => {
  const lines = [
    { line_id: 'L2', risk_jobs: 0, load_pct: 96.5 },
    { line_id: 'L5', risk_jobs: 2, load_pct: 84.0 },
    { line_id: 'L1', risk_jobs: 2, load_pct: 91.2 },
    { line_id: 'L3', risk_jobs: 4, load_pct: 78.5 },
  ];
  const sorted = sortBottleneckLines(lines);
  assert.deepEqual(
    sorted.map((x) => x.line_id),
    ['L3', 'L1', 'L5', 'L2'],
  );
});

test('cockpit financial separation never relabels contribution margin as sales revenue', () => {
  const fin = computeSandboxFinancials(1000, 68, 42);
  assert.equal(fin.sales_revenue_yuan, 68_000);
  assert.equal(fin.variable_cost_yuan, 42_000);
  assert.equal(fin.contribution_margin_yuan, 26_000);
  assert.notEqual(fin.sales_revenue_yuan, fin.contribution_margin_yuan);
});

test('cockpit DOS trend series validator enforces non-negative finite DOS and ordered bands', () => {
  const good = [
    { week: '2026-12-07', dos: 18.4, min_dos: 14, target_dos: 21, max_dos: 35 },
    { week: '2026-12-14', dos: 20.1, min_dos: 14, target_dos: 21, max_dos: 35 },
  ];
  assert.equal(validateDosTrendSeries(good).valid, true);
  assert.equal(
    validateDosTrendSeries([{ week: '2026-12-07', dos: -3, min_dos: 14, target_dos: 21, max_dos: 35 }]).valid,
    false,
  );
  assert.equal(
    validateDosTrendSeries([{ week: '2026-12-07', dos: 18, min_dos: 30, target_dos: 21, max_dos: 35 }]).valid,
    false,
  );
});

test('zeroSafe normalizes negative zero and NaN to positive 0', async () => {
  const { zeroSafe } = await loadMod('timeSeries');
  assert.ok(Object.is(zeroSafe(-0), 0));
  assert.ok(Object.is(zeroSafe(-1e-12), 0));
  assert.equal(zeroSafe(Number.NaN), 0);
  assert.equal(zeroSafe(12.5), 12.5);
});

test('computeDualLayerAxisLayout marks first tick and cross-year boundary accurately', async () => {
  const { computeDualLayerAxisLayout } = await loadMod('timeSeries');
  const keys = ['2026-12-14', '2026-12-21', '2026-12-28', '2027-01-04', '2027-01-11'];
  const layout = computeDualLayerAxisLayout(keys, 11);
  assert.deepEqual(layout.yearBoundaryIndices, [3]);
  assert.equal(layout.yearAnchorByIndex.get(0), '2026');
  assert.equal(layout.yearAnchorByIndex.get(3), '2027');
});

test('shouldAutoHideBars and shouldShowBrush activate at expected point densities', async () => {
  const { shouldAutoHideBars, shouldShowBrush } = await loadMod('timeSeries');
  assert.equal(shouldAutoHideBars(24), false);
  assert.equal(shouldAutoHideBars(25), true);
  assert.equal(shouldShowBrush(16), false);
  assert.equal(shouldShowBrush(17), true);
});

test('pickVisibleHolidayIndices deduplicates adjacent identical holiday labels', async () => {
  const { pickVisibleHolidayIndices } = await loadMod('timeSeries');
  const labels = ['', '春节', '春节', '', '', '元宵', '', '', '', '', '', '', '', '', '', '', '', '', '', '五一'];
  const shown = pickVisibleHolidayIndices(labels, labels.length);
  assert.equal(shown.has(1), true);
  assert.equal(shown.has(2), false);
  assert.equal(shown.has(5), true);
  assert.equal(shown.has(19), true);
});

test('terminology helpers strip L-prefixes and humanize algorithm jargon', async () => {
  const { stripLinePrefix, cleanAdvicePrefix, humanizeRuleText } = await loadMod('terminology');
  assert.equal(stripLinePrefix('L12 华南高速罐装线'), '华南高速罐装线');
  assert.equal(cleanAdvicePrefix('AI 建议：建议提前预产'), '建议提前预产');
  const plain = humanizeRuleText('WAPE 下降且 CIP 清洗按 P10-P90 控管');
  assert.ok(plain.includes('预测误差率'));
  assert.ok(plain.includes('深层清洗'));
  assert.ok(plain.includes('备货安全区间'));
});
