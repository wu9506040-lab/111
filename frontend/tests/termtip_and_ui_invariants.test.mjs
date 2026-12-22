import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = process.env.FRONTEND_ROOT || path.resolve(__dirname, '..');
const srcDir = path.join(frontendRoot, 'src');

function collectSourceFiles(dir, exts = new Set(['.ts', '.tsx'])) {
  const out = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === '__tests__' || entry.name === 'node_modules') continue;
      out.push(...collectSourceFiles(full, exts));
    } else if (exts.has(path.extname(entry.name))) {
      out.push(full);
    }
  }
  return out;
}

const termTipSource = fs.readFileSync(path.join(srcDir, 'components', 'TermTip.tsx'), 'utf8');
const appCssSource = fs.readFileSync(path.join(srcDir, 'styles', 'app.css'), 'utf8');
const allSrcFiles = collectSourceFiles(srcDir);

const REQUIRED_TERMS = [
  'WAPE',
  'FVA',
  'OTIF',
  'DOS',
  'MOQ',
  'ATP',
  'CP-SAT',
  'MTTR',
  'Pegging',
  'RCCP',
  'WIP',
  'CIP',
  'QMS',
];

function scanForbidden(needle) {
  const hits = [];
  for (const file of allSrcFiles) {
    const content = fs.readFileSync(file, 'utf8');
    if (content.includes(needle)) {
      hits.push(path.relative(frontendRoot, file));
    }
  }
  return hits;
}

// --- Tests (10) ---

test('TermTip.tsx exports all 13 required supply-chain glossary terms', () => {
  assert.ok(termTipSource.includes('export const TERM_GLOSSARY'), 'TERM_GLOSSARY must be exported');
  for (const term of REQUIRED_TERMS) {
    const pattern = new RegExp(`(['"]?)${term.replace('-', '\\-')}\\1\\s*:\\s*\\{`);
    assert.match(termTipSource, pattern, `Missing glossary entry for ${term} in TermTip.tsx`);
  }
});

test('every TermTip glossary entry includes zhName and plain-language explanation', () => {
  const zhMatches = termTipSource.match(/zhName:\s*'[^']+'/g) || [];
  const plainMatches = termTipSource.match(/plain:\s*'[^']+'/g) || [];
  assert.ok(zhMatches.length >= REQUIRED_TERMS.length, `Expected >= ${REQUIRED_TERMS.length} zhName entries`);
  assert.ok(plainMatches.length >= REQUIRED_TERMS.length, `Expected >= ${REQUIRED_TERMS.length} plain entries`);
});

test('app.css defines sticky .v3-calc-actions bottom bar for /sop', () => {
  const stickyBlock = /\.v3-calc-actions\s*\{[^}]*position:\s*sticky;[^}]*bottom:\s*0;/s;
  assert.match(appCssSource, stickyBlock, '.v3-calc-actions must be position: sticky; bottom: 0;');
});

test('app.css includes narrow-screen cockpit chart min-height >= 320px guard', () => {
  assert.match(
    appCssSource,
    /@media\s*\(max-width:\s*1240px\)[\s\S]*?\.v3-chart-canvas\s*\{[^}]*min-height:\s*320px;/,
    'Narrow-screen cockpit must enforce .v3-chart-canvas min-height: 320px',
  );
  assert.match(
    appCssSource,
    /\.cockpit-chart-canvas\s*\{[^}]*min-height:\s*360px;/,
    'Desktop cockpit chart canvas must enforce min-height: 360px',
  );
});

test('app.css defines opaque modal backdrop and solid modal card surface', () => {
  assert.match(
    appCssSource,
    /\.modal-backdrop\s*\{[^}]*background:\s*rgba\(15,\s*23,\s*42,\s*0\.45\)/,
    '.modal-backdrop must define dark translucent scrim',
  );
  assert.match(
    appCssSource,
    /\.modal-card[\s\S]*?background:\s*#ffffff\s*!important;[\s\S]*?opacity:\s*1\s*!important;/,
    '.modal-card must enforce solid opaque #ffffff background',
  );
});

test('frontend/src has 0 occurrences of forbidden .replace(/毛利 dirty relabeling', () => {
  assert.deepEqual(scanForbidden('.replace(/毛利'), []);
});

test('frontend/src has 0 occurrences of forbidden 预测净毛利 string', () => {
  assert.deepEqual(scanForbidden('预测净毛利'), []);
});

test('frontend/src has 0 occurrences of forbidden 净利润同向变动 string', () => {
  assert.deepEqual(scanForbidden('净利润同向变动'), []);
});

test('frontend/src has 0 occurrences of forbidden 销售金额率 string', () => {
  assert.deepEqual(scanForbidden('销售金额率'), []);
});

test('frontend/src has 0 occurrences of forbidden undefined趋势 string', () => {
  assert.deepEqual(scanForbidden('undefined趋势'), []);
});
