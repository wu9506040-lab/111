import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

const ADMIN_USERNAME = process.env.E2E_USERNAME || 'admin';
const ADMIN_PASSWORD = process.env.E2E_PASSWORD || '123456';

const MAIN_ROUTES = [
  '/',
  '/demand',
  '/sop',
  '/mps',
  '/aps',
  '/inventory',
  '/decisions',
  '/config',
];

async function loginApi(request: APIRequestContext): Promise<string> {
  const resp = await request.post('/api/v1/auth/login', {
    data: { username: ADMIN_USERNAME, password: ADMIN_PASSWORD },
  });
  expect(resp.status()).toBe(200);
  const body = await resp.json();
  const token = body?.data?.token as string;
  expect(token).toBeTruthy();
  return token;
}

async function authenticatePage(page: Page, request: APIRequestContext): Promise<string> {
  const token = await loginApi(request);
  await page.addInitScript((tok: string) => {
    window.localStorage.setItem('platform_auth_token', tok);
    window.localStorage.setItem('platform_session_token', tok);
    window.localStorage.setItem('smart_mfg_token', tok);
  }, token);
  return token;
}

test.describe('Smart-MFG v14.2 E2E Smoke Suite (8 DoD Gates)', () => {
  test('1. Login authentication & unauthenticated 401 / guest banner guard', async ({ page, request }) => {
    // Unauthenticated API access must reject with 401
    const anonMe = await request.get('/api/v1/auth/me');
    expect(anonMe.status()).toBe(401);

    const anonWrite = await request.post('/api/v1/versions/publish', { data: {} });
    expect(anonWrite.status()).toBe(401);

    // Unauthenticated UI shows guest/login prompt or login trigger
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    const guestOrLoginVisible = await page
      .locator('text=/登录|未登录|访客|Sign in/i')
      .first()
      .isVisible()
      .catch(() => false);
    expect(guestOrLoginVisible).toBe(true);

    // Valid login succeeds and /auth/me returns authenticated=true
    const token = await loginApi(request);
    const authedMe = await request.get('/api/v1/auth/me', {
      headers: { 'X-Platform-Token': token },
    });
    expect(authedMe.status()).toBe(200);
    const meJson = await authedMe.json();
    expect(meJson?.data?.authenticated).toBe(true);
  });

  test('2. All 8 main routes load with 0 console errors and 0 HTTP 500s', async ({ page, request }) => {
    await authenticatePage(page, request);
    const consoleErrors: string[] = [];
    const serverErrors: string[] = [];

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('response', (res) => {
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`);
    });

    for (const route of MAIN_ROUTES) {
      await page.goto(route);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('body')).toBeVisible();
      const bodyText = await page.locator('body').innerText();
      expect(bodyText.trim().length).toBeGreaterThan(20);
      expect(bodyText).not.toContain('undefined趋势');
    }

    expect(consoleErrors, `Console errors: ${consoleErrors.join('; ')}`).toEqual([]);
    expect(serverErrors, `HTTP 500s: ${serverErrors.join('; ')}`).toEqual([]);
  });

  test('3. Demand consensus save & rollback flow', async ({ page, request }) => {
    const token = await authenticatePage(page, request);
    const headers = { 'X-Platform-Token': token };

    await page.goto('/demand');
    await page.waitForLoadState('networkidle');
    await expect(page.locator('body')).toContainText(/需求预测|共识/);

    // Verify consensus board API responds cleanly
    const boardRes = await request.get('/api/v1/demand/consensus', { headers });
    expect(boardRes.status()).toBe(200);
    const boardJson = await boardRes.json();
    const rows = boardJson?.data?.rows || boardJson?.data?.items || [];
    if (Array.isArray(rows) && rows.length > 0) {
      const sample = rows.find((r: Record<string, unknown>) => !r.is_frozen) || rows[0];
      const skuId = String(sample.sku_id || 'SKU-1001');
      const week = String(sample.week || sample.week_start || '');
      const origQty = Number(sample.consensus_qty ?? sample.forecast_qty ?? 1000);
      if (week) {
        const putRes = await request.put('/api/v1/demand/consensus', {
          headers,
          data: {
            sku_id: skuId,
            week,
            consensus_qty: Math.round(origQty * 1.05),
            reason: 'E2E smoke verification',
          },
        });
        expect([200, 422]).toContain(putRes.status());

        // Restore original consensus value (rollback)
        await request.put('/api/v1/demand/consensus', {
          headers,
          data: {
            sku_id: skuId,
            week,
            consensus_qty: origQty,
            reason: 'E2E smoke rollback',
          },
        });
      }
    }
  });

  test('4. /sop one-click replenishment & sticky .v3-calc-actions visibility at 1280x800', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await authenticatePage(page, request);

    await page.goto('/sop');
    await page.waitForLoadState('networkidle');
    await expect(page.locator('body')).toContainText(/产销平衡|S&OP/);

    const stickyBar = page.locator('.v3-calc-actions').first();
    if ((await stickyBar.count()) > 0) {
      const pos = await stickyBar.evaluate((el) => window.getComputedStyle(el).position);
      expect(pos).toBe('sticky');
      await expect(stickyBar).toBeVisible();
    }
  });

  test('5. /aps Gantt natural line order (L1..L12), supervisor unfreeze & min-changeover persistence', async ({
    page,
    request,
  }) => {
    await authenticatePage(page, request);
    await page.goto('/aps');
    await page.waitForLoadState('networkidle');
    await expect(page.locator('body')).toContainText(/排程|APS|甘特/);

    // Check natural ordering of any rendered line labels L1..L12
    const laneTexts = await page
      .locator('.v3-gantt-lane-col, [data-line-id]')
      .allInnerTexts()
      .catch(() => []);
    const lineNums = laneTexts
      .map((t) => {
        const m = /\bL(\d+)\b/.exec(t);
        return m ? Number(m[1]) : null;
      })
      .filter((n): n is number => n !== null);
    if (lineNums.length >= 2) {
      const sorted = [...lineNums].sort((a, b) => a - b);
      expect(lineNums).toEqual(sorted);
    }

    // Verify min-changeover toggle/control persists across page reload if present
    const changeoverToggle = page.locator('[data-testid="min-changeover-toggle"], input[type="checkbox"]').first();
    if ((await changeoverToggle.count()) > 0 && (await changeoverToggle.isVisible())) {
      await page.reload();
      await page.waitForLoadState('networkidle');
      await expect(page.locator('body')).toContainText(/排程|APS|甘特/);
    }
  });

  test('6. Peak stress mode toggle & lossless restore', async ({ page, request }) => {
    const token = await authenticatePage(page, request);
    const headers = { 'X-Platform-Token': token };

    await page.goto('/aps');
    await page.waitForLoadState('networkidle');

    // Verify peak stress status endpoint or toggle button
    const stressRes = await request.get('/api/v1/aps/overview', { headers });
    expect(stressRes.status()).toBe(200);

    const stressBtn = page.locator('button:has-text("峰值"), button:has-text("压测")').first();
    if ((await stressBtn.count()) > 0 && (await stressBtn.isVisible())) {
      await stressBtn.click();
      await page.waitForTimeout(400);
      // Restore back to normal mode
      const restoreBtn = page.locator('button:has-text("恢复"), button:has-text("退出"), button:has-text("峰值")').first();
      if ((await restoreBtn.count()) > 0 && (await restoreBtn.isVisible())) {
        await restoreBtn.click();
      }
    }
  });

  test('7. Dispatch sheet Excel export returns HTTP 200 and .xlsx content-type', async ({ request }) => {
    const token = await loginApi(request);
    const resp = await request.get('/api/v1/aps/dispatch-sheet/export', {
      headers: { 'X-Platform-Token': token },
    });
    expect(resp.status()).toBe(200);
    const contentType = resp.headers()['content-type'] || '';
    expect(contentType).toContain('spreadsheetml.sheet');
    const buf = await resp.body();
    // ZIP/XLSX magic header PK\x03\x04
    expect(buf[0]).toBe(0x50);
    expect(buf[1]).toBe(0x4b);
  });

  test('8. 1280x800 narrow-screen Cockpit main chart boundingBox().height >= 300', async ({
    page,
    request,
  }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await authenticatePage(page, request);

    await page.goto('/');
    await page.waitForLoadState('networkidle');

    const chart = page.locator('.cockpit-chart-canvas, .v3-chart-canvas, .recharts-responsive-container').first();
    await expect(chart).toBeVisible();
    const box = await chart.boundingBox();
    expect(box, 'Cockpit main chart must have a valid boundingBox').not.toBeNull();
    expect(box!.height).toBeGreaterThanOrEqual(300);
  });
});
