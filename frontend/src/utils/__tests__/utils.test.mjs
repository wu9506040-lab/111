import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

const distDir = process.env.TEST_DIST_DIR;
assert.ok(distDir, 'TEST_DIST_DIR must be set by run-tests.mjs');

const loadMod = (name) => import(pathToFileURL(path.join(distDir, `${name}.js`)).href);

test('safeJsonParse returns parsed value or fallback without throwing', async () => {
  const { safeJsonParse } = await loadMod('safeJson');
  assert.deepEqual(safeJsonParse('{"a":1}', {}), { a: 1 });
  assert.deepEqual(safeJsonParse('{broken json', { ok: false }), { ok: false });
  assert.equal(safeJsonParse(null, 'fallback'), 'fallback');
  assert.equal(safeJsonParse('', 42), 42);
});

test('validateDateRange catches inverted ranges and accepts valid ranges', async () => {
  const { validateDateRange } = await loadMod('timeSeries');
  assert.equal(validateDateRange('2026-01-01', '2026-12-31').valid, true);
  assert.equal(validateDateRange('', '').valid, true);
  const bad = validateDateRange('2026-12-31', '2026-01-01');
  assert.equal(bad.valid, false);
  assert.ok(bad.error && bad.error.length > 0);
});

test('resolveGranularity switches smoothly across week/month/quarter', async () => {
  const { resolveGranularity } = await loadMod('timeSeries');
  assert.equal(resolveGranularity('auto', 8), 'week');
  assert.equal(resolveGranularity('auto', 26), 'month');
  assert.equal(resolveGranularity('auto', 60), 'month');
  assert.equal(resolveGranularity('quarter', 8), 'quarter');
});

test('formatWeekAxis and formatMonthAxis format natural calendar dates without W-code noise', async () => {
  const { formatWeekAxis, formatMonthAxis } = await loadMod('weekFormat');
  const tickSameYear = formatWeekAxis('2026-12-14', 2026);
  assert.match(tickSameYear, /12\/14/);
  assert.doesNotMatch(tickSameYear, /W\d+/);
  const tickMonth = formatMonthAxis('2027-01-04');
  assert.equal(tickMonth, '1月');
});
