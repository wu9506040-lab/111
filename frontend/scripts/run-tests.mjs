import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..');
const outDir = fs.mkdtempSync(path.join(os.tmpdir(), 'smart-mfg-ui-tests-'));

const tscBin = path.join(rootDir, 'node_modules', 'typescript', 'bin', 'tsc');

try {
  // Compile utility modules to ESM JS in temp dir
  execFileSync(
    process.execPath,
    [
      tscBin, 'src/utils/weekFormat.ts',
      'src/utils/timeSeries.ts',
      'src/utils/csv.ts',
      'src/utils/safeJson.ts',
      '--outDir',
      outDir,
      '--module',
      'es2022',
      '--target',
      'es2022',
      '--moduleResolution',
      'bundler',
      '--skipLibCheck',
    ],
    { cwd: rootDir, stdio: 'inherit' },
  );

  // Mark compiled temp folder as ESM so Node imports .js files natively
  fs.writeFileSync(path.join(outDir, 'package.json'), JSON.stringify({ type: 'module' }));

  // Run Node native test runner against compiled modules
  execFileSync(process.execPath, ['--test', path.join(rootDir, 'src/utils/__tests__/utils.test.mjs')], {
    cwd: rootDir,
    stdio: 'inherit',
    env: { ...process.env, TEST_DIST_DIR: outDir },
  });
} finally {
  fs.rmSync(outDir, { recursive: true, force: true });
}
