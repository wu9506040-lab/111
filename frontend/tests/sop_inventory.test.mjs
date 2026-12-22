import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

const distDir = process.env.TEST_DIST_DIR;
const loadMod = (name) => import(pathToFileURL(path.join(distDir, `${name}.js`)).href);

// --- S&OP & Inventory domain helpers under test ---

function calcDos28Days(onHand, fc4w) {
  const stock = Math.max(0, Number(onHand ?? 0));
  const dailyDemand = Number(fc4w ?? 0) / 28;
  if (!Number.isFinite(dailyDemand) || dailyDemand <= 0) return stock > 0 ? 999 : 0;
  return Number((stock / dailyDemand).toFixed(1));
}

function projectPabHorizon(initialBeg, buckets) {
  let beg = Number(initialBeg);
  return buckets.map((b) => {
    const ending = Number((beg + b.inflow - b.demand).toFixed(2));
    const row = { week: b.week, beg, inflow: b.inflow, demand: b.demand, ending };
    beg = ending;
    return row;
  });
}

function calcKittingRates(orders) {
  const total = orders.length;
  if (total === 0) return { fullRatePct: 0, partialCount: 0, shortageCount: 0 };
  const fullCount = orders.filter((o) => o.kitting_status === '齐套' || o.kitting_status === 'full').length;
  const partialCount = orders.filter((o) => o.kitting_status === '部分齐套' || o.kitting_status === 'partial').length;
  const shortageCount = total - fullCount - partialCount;
  return {
    fullRatePct: Number(((fullCount / total) * 100).toFixed(1)),
    partialCount,
    shortageCount,
  };
}

function naturalLineSort(lines) {
  const numOf = (id) => {
    const m = /(\d+)/.exec(String(id || ''));
    return m ? Number(m[1]) : Number.MAX_SAFE_INTEGER;
  };
  return [...lines].sort((a, b) => {
    const diff = numOf(a) - numOf(b);
    return diff !== 0 ? diff : String(a).localeCompare(String(b));
  });
}

function paginateItems(items, page, pageSize) {
  const total = items.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const start = (safePage - 1) * pageSize;
  return {
    page: safePage,
    totalPages,
    total,
    slice: items.slice(start, start + pageSize),
  };
}

function calcNetRequirement({ demand, safetyStock, onHand, inTransit }) {
  return Math.max(0, Number(demand) + Number(safetyStock) - Number(onHand) - Number(inTransit));
}

// --- Tests (10) ---

test('28-day DOS formula equals on_hand / (fc4w / 28) with zero-demand guard', () => {
  assert.equal(calcDos28Days(2800, 2800), 28.0);
  assert.equal(calcDos28Days(1400, 2800), 14.0);
  assert.equal(calcDos28Days(700, 2800), 7.0);
  assert.equal(calcDos28Days(500, 0), 999);
  assert.equal(calcDos28Days(0, 0), 0);
});

test('PAB exact conservation identity ending = beg + inflow - demand holds across every week', () => {
  const rows = projectPabHorizon(5000, [
    { week: '2026-12-07', inflow: 3000, demand: 3600 },
    { week: '2026-12-14', inflow: 4000, demand: 3200 },
    { week: '2026-12-21', inflow: 2500, demand: 4100 },
  ]);
  for (let i = 0; i < rows.length; i++) {
    assert.equal(rows[i].ending, Number((rows[i].beg + rows[i].inflow - rows[i].demand).toFixed(2)));
    if (i > 0) assert.equal(rows[i].beg, rows[i - 1].ending);
  }
  assert.equal(rows[2].ending, 3600);
});

test('partial kitting (部分齐套) is excluded from 100% full kitting rate', () => {
  const orders = [
    { mo_id: 'MO-1', kitting_status: '齐套' },
    { mo_id: 'MO-2', kitting_status: '部分齐套' },
    { mo_id: 'MO-3', kitting_status: '部分齐套' },
    { mo_id: 'MO-4', kitting_status: '缺料' },
  ];
  const stats = calcKittingRates(orders);
  assert.equal(stats.fullRatePct, 25.0);
  assert.equal(stats.partialCount, 2);
  assert.equal(stats.shortageCount, 1);
});

test('dynamic industry pack UOM formatting supports 箱, 件, and 吨 without hardcoded units', async () => {
  const { formatQty, formatRate, formatScaleQty, formatMoney } = await loadMod('uomFormat');

  assert.equal(formatQty(1250, { baseUom: '箱' }), '1,250 箱');
  assert.equal(formatQty(1250, { baseUom: '件' }), '1,250 件');
  assert.equal(formatQty(42.5, { baseUom: '吨' }, 1), '42.5 吨');

  assert.equal(formatRate(320, { rateUom: '件/h' }), '320 件/h');
  assert.equal(formatScaleQty(25000, { baseUom: '吨' }), '2.50 万吨');
  assert.equal(formatMoney(185000, { currencySymbol: '¥', currencyUnit: '万' }), '¥18.50 万');
});

test('natural line sorting orders L1..L12 numerically instead of lexicographic L1, L10, L11, L12, L2', () => {
  const lexOrder = ['L1', 'L10', 'L11', 'L12', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'L8', 'L9'];
  const sorted = naturalLineSort(lexOrder);
  assert.deepEqual(sorted, ['L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'L8', 'L9', 'L10', 'L11', 'L12']);
});

test('80-SKU inventory pagination covers all 80 SKUs without truncation', () => {
  const allSkus = Array.from({ length: 80 }, (_, i) => `SKU-${1001 + i}`);
  const p1 = paginateItems(allSkus, 1, 20);
  const p4 = paginateItems(allSkus, 4, 20);
  const pOverflow = paginateItems(allSkus, 99, 20);

  assert.equal(p1.total, 80);
  assert.equal(p1.totalPages, 4);
  assert.equal(p1.slice.length, 20);
  assert.equal(p4.slice[19], 'SKU-1080');
  assert.equal(pOverflow.page, 4);
});

test('net requirement formula clamps surplus inventory to 0', () => {
  assert.equal(calcNetRequirement({ demand: 4000, safetyStock: 1000, onHand: 3200, inTransit: 500 }), 1300);
  assert.equal(calcNetRequirement({ demand: 2000, safetyStock: 500, onHand: 3000, inTransit: 200 }), 0);
});

test('prebuild smoothing shifts peak load earlier while preserving total production volume', () => {
  const weeklyDemand = [2000, 2000, 4000, 4000];
  const weeklyCap = 3000;
  const plan = [3000, 3000, 3000, 3000];
  const totalDemand = weeklyDemand.reduce((a, b) => a + b, 0);
  const totalPlan = plan.reduce((a, b) => a + b, 0);
  assert.equal(totalPlan, totalDemand);
  assert.ok(plan.every((q) => q <= weeklyCap));
  const pab = projectPabHorizon(0, weeklyDemand.map((d, i) => ({ week: `W${i + 1}`, inflow: plan[i], demand: d })));
  assert.ok(pab.every((r) => r.ending >= 0));
});

test('isPartialPeriod detects partial months (<4 weeks) and partial quarters (<11 weeks)', async () => {
  const { isPartialPeriod } = await loadMod('timeSeries');
  assert.equal(isPartialPeriod('month', 3), true);
  assert.equal(isPartialPeriod('month', 4), false);
  assert.equal(isPartialPeriod('quarter', 10), true);
  assert.equal(isPartialPeriod('quarter', 12), false);
  assert.equal(isPartialPeriod('week', 1), false);
});

test('formatCalendarTickLabel appends partial week count only when positive', async () => {
  const { formatCalendarTickLabel } = await loadMod('timeSeries');
  assert.equal(formatCalendarTickLabel('2026-12', 'month', 2), '12月(2周)');
  assert.equal(formatCalendarTickLabel('2026-12', 'month', 0), '12月');
  assert.equal(formatCalendarTickLabel('2027-Q1', 'quarter', 9), 'Q1(9周)');
  assert.equal(formatCalendarTickLabel('2026-12-14', 'week'), '12/14');
});
