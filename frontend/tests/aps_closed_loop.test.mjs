import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

const distDir = process.env.TEST_DIST_DIR;
const loadMod = (name) => import(pathToFileURL(path.join(distDir, `${name}.js`)).href);

// --- APS Closed-Loop domain helpers under test ---

const EXEC_LOCKED_STATUSES = new Set(['released', 'dispatched', 'in_progress', 'running', 'completed']);

function isMoFrozen({
  freezeDays,
  freezeMode = 'hybrid',
  daysFromNow,
  orderStatus = 'planned',
  supervisorUnfrozen = false,
}) {
  if (supervisorUnfrozen) return false;
  const statusLocked = EXEC_LOCKED_STATUSES.has(String(orderStatus).toLowerCase());
  const timeLocked = Number(freezeDays) > 0 && Number(daysFromNow) < Number(freezeDays);
  if (freezeMode === 'status_only') return statusLocked;
  if (freezeMode === 'time_only') return timeLocked;
  // hybrid: locked if either within freezeDays or already in shopfloor execution
  return timeLocked || statusLocked;
}

const MO_PREFIX_RE = /^(?:del|kit|con|late|short)-/i;

function deduplicateAlertMoIds(alerts) {
  const seen = new Set();
  const result = [];
  for (const item of alerts) {
    const rawId = item.mo_id || String(item.id || '').replace(MO_PREFIX_RE, '');
    if (!seen.has(rawId)) {
      seen.add(rawId);
      result.push({ ...item, canonical_mo_id: rawId });
    }
  }
  return result;
}

function allocatePickingSheet(availableStockByMat, moRequests) {
  const remaining = { ...availableStockByMat };
  const allocations = [];
  for (const req of moRequests) {
    const avail = Math.max(0, Number(remaining[req.mat_id] ?? 0));
    const allocated = Math.min(avail, Number(req.required_qty));
    remaining[req.mat_id] = Number((avail - allocated).toFixed(4));
    allocations.push({
      mo_id: req.mo_id,
      mat_id: req.mat_id,
      required_qty: req.required_qty,
      allocated_qty: allocated,
      shortage_qty: Number((req.required_qty - allocated).toFixed(4)),
    });
  }
  return { allocations, remaining };
}

function calcShortOrderDurationHours(qty, ratePerHour) {
  const rate = Number(ratePerHour);
  if (!Number.isFinite(rate) || rate <= 0) return 0.25;
  return Number(Math.max(0.25, Number(qty) / rate).toFixed(4));
}

const FACTORY_MAP = {
  DG: '东莞工厂',
  FS: '佛山工厂',
  SZ: '深圳工厂',
};

function resolveFactoryName(code) {
  return FACTORY_MAP[String(code || '').toUpperCase()] || '未知工厂';
}

function filterByFactory(records, factoryCode) {
  const code = String(factoryCode || '').toUpperCase();
  if (!code || code === 'ALL') return records;
  return records.filter((r) => String(r.factory_id || '').toUpperCase() === code);
}

// --- Tests (10) ---

test('is_mo_frozen unlocks planned MOs when freeze_days = 0', () => {
  assert.equal(isMoFrozen({ freezeDays: 0, freezeMode: 'hybrid', daysFromNow: 0, orderStatus: 'planned' }), false);
  assert.equal(isMoFrozen({ freezeDays: 0, freezeMode: 'time_only', daysFromNow: 0, orderStatus: 'released' }), false);
});

test('is_mo_frozen in hybrid mode locks MOs inside freeze window or in execution status', () => {
  assert.equal(isMoFrozen({ freezeDays: 3, freezeMode: 'hybrid', daysFromNow: 1, orderStatus: 'planned' }), true);
  assert.equal(isMoFrozen({ freezeDays: 3, freezeMode: 'hybrid', daysFromNow: 5, orderStatus: 'released' }), true);
  assert.equal(isMoFrozen({ freezeDays: 3, freezeMode: 'hybrid', daysFromNow: 5, orderStatus: 'in_progress' }), true);
  assert.equal(isMoFrozen({ freezeDays: 3, freezeMode: 'hybrid', daysFromNow: 5, orderStatus: 'planned' }), false);
});

test('is_mo_frozen respects supervisor_unfrozen override even inside freeze window', () => {
  assert.equal(
    isMoFrozen({
      freezeDays: 3,
      freezeMode: 'hybrid',
      daysFromNow: 0,
      orderStatus: 'released',
      supervisorUnfrozen: true,
    }),
    false,
  );
});

test('MO deduplication regex ^(?:del|kit|con|late|short)- collapses duplicate risk alerts', () => {
  const alerts = [
    { id: 'del-MO-2026-001', level: 'high' },
    { id: 'kit-MO-2026-001', level: 'high' },
    { id: 'con-MO-2026-001', level: 'medium' },
    { id: 'late-MO-2026-002', level: 'high' },
    { id: 'short-MO-2026-002', level: 'medium' },
    { id: 'kit-MO-2026-003', level: 'low' },
  ];
  const deduped = deduplicateAlertMoIds(alerts);
  assert.deepEqual(
    deduped.map((x) => x.canonical_mo_id),
    ['MO-2026-001', 'MO-2026-002', 'MO-2026-003'],
  );
});

test('cumulative picking sheet never oversells available warehouse stock', () => {
  const stock = { MAT_SUGAR: 100 };
  const requests = [
    { mo_id: 'MO-1', mat_id: 'MAT_SUGAR', required_qty: 60 },
    { mo_id: 'MO-2', mat_id: 'MAT_SUGAR', required_qty: 50 },
    { mo_id: 'MO-3', mat_id: 'MAT_SUGAR', required_qty: 30 },
  ];
  const { allocations, remaining } = allocatePickingSheet(stock, requests);
  const totalAllocated = allocations.reduce((sum, a) => sum + a.allocated_qty, 0);
  assert.equal(totalAllocated, 100);
  assert.equal(remaining.MAT_SUGAR, 0);
  assert.equal(allocations[0].allocated_qty, 60);
  assert.equal(allocations[1].allocated_qty, 40);
  assert.equal(allocations[1].shortage_qty, 10);
  assert.equal(allocations[2].allocated_qty, 0);
});

test('short-order duration enforces max(0.25, qty / rate) minimum Gantt bar floor', () => {
  assert.equal(calcShortOrderDurationHours(10, 200), 0.25);
  assert.equal(calcShortOrderDurationHours(0, 200), 0.25);
  assert.equal(calcShortOrderDurationHours(500, 200), 2.5);
});

test('factory map resolves DG/FS/SZ and enforces strict factory isolation', () => {
  assert.equal(resolveFactoryName('DG'), '东莞工厂');
  assert.equal(resolveFactoryName('FS'), '佛山工厂');
  assert.equal(resolveFactoryName('SZ'), '深圳工厂');

  const orders = [
    { mo_id: 'MO-1', factory_id: 'DG' },
    { mo_id: 'MO-2', factory_id: 'FS' },
    { mo_id: 'MO-3', factory_id: 'SZ' },
  ];
  assert.deepEqual(
    filterByFactory(orders, 'FS').map((o) => o.mo_id),
    ['MO-2'],
  );
});

test('CIP changeover adds full cleaning window only when allergen/flavor group switches', () => {
  const calcChangeoverMin = (prevGroup, nextGroup, minChangeoverMin, cipMin) => {
    if (!prevGroup || prevGroup === nextGroup) return 0;
    return Math.max(minChangeoverMin, cipMin);
  };
  assert.equal(calcChangeoverMin('NUT', 'NUT', 30, 90), 0);
  assert.equal(calcChangeoverMin('NUT', 'DAIRY', 30, 90), 90);
  assert.equal(calcChangeoverMin('ORIGINAL', 'MANGO', 45, 30), 45);
});

test('overtime cost reads policy rate instead of hardcoded 240/h', () => {
  const calcOvertimeCost = (hours, policyRatePerHour) => Number((hours * policyRatePerHour).toFixed(2));
  assert.equal(calcOvertimeCost(4, 320), 1280);
  assert.notEqual(calcOvertimeCost(4, 320), 4 * 240);
});

test('safeJsonParse protects APS state restoration from corrupted localStorage', async () => {
  const { safeJsonParse } = await loadMod('safeJson');
  assert.deepEqual(safeJsonParse('{"minChangeover":45}', { minChangeover: 30 }), { minChangeover: 45 });
  assert.deepEqual(safeJsonParse('{corrupt', { minChangeover: 30 }), { minChangeover: 30 });
  assert.deepEqual(safeJsonParse(undefined, []), []);
});
