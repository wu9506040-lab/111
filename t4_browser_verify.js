// T4 QA 端到端：自管 uvicorn/vite，实体 Chrome 打开 /board，逐条取证并截图。
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');
const { chromium } = require('C:/Users/Administrator/.workbuddy/skills/playwright-browser-use/node_modules/playwright-core');

const ROOT = 'E:/xiangmu';
const PY = 'C:/Users/Administrator/.workbuddy/binaries/python/versions/3.13.12/python.exe';
const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const BOARD_URL = 'http://127.0.0.1:3000/board?as_of=2025-08-01';
const results = { startedAt: new Date().toISOString(), checks: [], screenshots: [], errors: [] };
const children = [];

function record(name, pass, detail) {
  results.checks.push({ name, pass, detail });
  console.log(`${pass ? 'PASS' : 'FAIL'} | ${name} | ${detail}`);
}

async function waitPort(url, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (res.ok) return;
    } catch (_) { /* retry */ }
    await new Promise((r) => setTimeout(r, 1000));
  }
  throw new Error(`端口未就绪: ${url}`);
}

async function bodyText(page) { return page.locator('body').innerText(); }

async function domScan(page) {
  return page.evaluate(() => {
    const text = document.body.innerText;
    const controls = [...document.querySelectorAll('input, textarea, select')].map((el) => ({
      tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '',
      placeholder: el.getAttribute('placeholder') || '', label: el.getAttribute('aria-label') || '',
    }));
    const terms = ['16 项指标', '16项指标', '路由理由', '画像理由', 'SHAP', 'shap', 'run_id', '模型名', '参数名',
      'SKU 编码输入', '商品搜索', '商品筛选'];
    return { controls, hits: terms.filter((t) => text.includes(t)), textLength: text.length };
  });
}

async function drawerText(page) {
  const drawer = page.locator('.MuiDrawer-paper').last();
  return (await drawer.count()) ? (await drawer.innerText()) : '';
}

async function main() {
  // 1) 自管服务
  const uvicornLog = fs.openSync(path.join(ROOT, 'T4_uvicorn_browser.log'), 'w');
  const uvicorn = spawn(PY, ['-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', '8010'],
    { cwd: ROOT, stdio: ['ignore', uvicornLog, uvicornLog] });
  children.push(uvicorn);
  const vite = spawn('npm', ['run', 'dev', '--', '--host', '127.0.0.1'],
    { cwd: path.join(ROOT, 'frontend'), stdio: 'ignore', shell: true });
  children.push(vite);
  await waitPort('http://127.0.0.1:8010/docs', 60000);
  await waitPort('http://127.0.0.1:3000/', 60000);
  await waitPort('http://127.0.0.1:8000/docs', 60000);
  record('服务启动', true, '自管 uvicorn:8010 + vite:3000，浏览器代理后端 8000 均就绪');

  // 2) 新进程冷缓存真调（约 160s）
  const warmStart = Date.now();
  const res = await fetch('http://127.0.0.1:8010/v1/board/overview?as_of=2025-08-01T00:00:00Z',
    { headers: { 'X-Tenant-Id': 'tenant-e2e-demo' }, signal: AbortSignal.timeout(400000) });
  const envelope = await res.json();
  record('后端冷缓存真调', res.status === 200 && envelope.code === 'OK',
    `HTTP=${res.status} code=${envelope.code} 耗时=${((Date.now() - warmStart) / 1000).toFixed(1)}s total=${envelope.data && envelope.data.total.value}`);

  // 3) 实体 Chrome
  let browser;
  try {
    browser = await chromium.launch({ executablePath: CHROME, headless: false });
  } catch (e) {
    results.errors.push(`headful 启动失败，转 headless: ${e.message}`);
    browser = await chromium.launch({ executablePath: CHROME, headless: true });
  }
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.setDefaultTimeout(30000);
  await page.goto(BOARD_URL, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.getByText('全公司总量', { exact: true }).first().waitFor({ timeout: 90000 });
  await page.waitForTimeout(1500);

  // 判据 5：初始 DOM 扫描
  const initialScan = await domScan(page);
  results.initialScan = initialScan;
  record('判据5-初始DOM无单品输入/算法字段', initialScan.controls.length === 0 && initialScan.hits.length === 0,
    `控件=${JSON.stringify(initialScan.controls)} 关键词命中=${JSON.stringify(initialScan.hits)}`);
  record('判据4-初始无抽屉', (await page.locator('.MuiDrawer-paper').count()) === 0, '抽屉节点数=0');

  // 判据 2：图元素
  const chart = await page.evaluate(() => {
    const trend = document.querySelector('svg[aria-label*="全公司合计"]');
    return {
      allPolylines: document.querySelectorAll('svg polyline').length,
      trendPolylines: trend ? trend.querySelectorAll('polyline').length : -1,
      trendPolygons: trend ? trend.querySelectorAll('polygon').length : -1,
      legend: [...document.querySelectorAll('svg')].map((s) => s.getAttribute('aria-label') || '').join(' | '),
    };
  });
  results.chart = chart;
  record('判据2-趋势图一条历史线+一条预测带', chart.trendPolylines === 1 && chart.trendPolygons === 1,
    `趋势图polyline=${chart.trendPolylines} polygon=${chart.trendPolygons} 全页polyline=${chart.allPolylines}(含总量卡sparkline)`);
  const mainText = await bodyText(page);
  record('判据2-图例全公司口径', mainText.includes('淡蓝带是接下来可能落到的范围（全公司合计口径）'),
    mainText.includes('淡蓝带是接下来可能落到的范围（全公司合计口径）') ? '图例含全公司合计口径' : '图例文案缺失');

  // 四块顺序
  const order = ['全公司总量', '预测趋势', '风险商品清单', '与计划 / 上期的偏差'].map((t) => mainText.indexOf(t));
  record('主屏四块顺序', order.every((v, i) => v >= 0 && (i === 0 || v > order[i - 1])), `位置=${JSON.stringify(order)}`);
  record('总量口径与截止', mainText.includes('数据截止：2025年8月1日') && mainText.includes('以销售记录为代理的需求量'),
    '显示口径与数据截止时间');

  // 判据 3：风险条目
  const riskText = mainText.includes('断货风险') || mainText.includes('积压风险') || mainText.includes('证据不足');
  const detailButtons = await page.getByRole('button', { name: '到部门看详情' }).count();
  record('判据3-风险SKU+原因+链接', riskText && detailButtons > 0,
    `风险原因可见=${riskText} 详情按钮数=${detailButtons}`);

  // 主屏截图
  const shotMain = path.join(ROOT, 'T4_board_main.png');
  await page.screenshot({ path: shotMain, fullPage: true });
  results.screenshots.push(shotMain);

  // 判据 4：四个解释入口
  const firstRisk = envelope.data.risks[0];
  const entries = [
    { name: '总量卡', selector: () => page.getByText('全公司总量', { exact: true }).first(), expect: '这个数是把每个商品的预测量加在一起得到的' },
    { name: '趋势图', selector: () => page.getByText('② 预测趋势（全公司合计）', { exact: true }).first(), expect: '图上只有全公司合计这一条' },
    { name: '风险条目', selector: () => page.getByText(firstRisk.reason, { exact: true }).first(), expect: '系统只把需要留意的商品标出来' },
    { name: '偏差块', selector: () => page.getByText('与上一期预测比：', { exact: false }).first(), expect: '没有可比基准时系统明说无可比基准' },
  ];
  for (const entry of entries) {
    try {
      await entry.selector().click();
      await page.locator('.MuiDrawer-paper').last().waitFor({ state: 'visible', timeout: 8000 });
      const text = await drawerText(page);
      const ok = text.includes(entry.expect) && text.includes('看完关掉即可回到总览。');
      record(`判据4-${entry.name}点开白话`, ok, `抽屉含期望文案=${text.includes(entry.expect)} 含固定尾句=${text.includes('看完关掉即可回到总览。')}`);
      const shot = path.join(ROOT, `T4_drawer_${entry.name}.png`);
      await page.screenshot({ path: shot, fullPage: false });
      results.screenshots.push(shot);
      await page.locator('.MuiDrawer-paper').last().getByRole('button', { name: '关闭' }).click();
      await page.locator('.MuiDrawer-paper').last().waitFor({ state: 'detached', timeout: 8000 }).catch(() => {});
      const after = await bodyText(page);
      record(`判据4-${entry.name}关闭无残留`, !after.includes(entry.expect) && (await page.locator('.MuiDrawer-paper').count()) === 0,
        `残留文案=${after.includes(entry.expect)} 抽屉数=${await page.locator('.MuiDrawer-paper').count()}`);
    } catch (e) {
      record(`判据4-${entry.name}`, false, `异常: ${e.message}`);
    }
  }

  // 判据 T3：风险下钻
  try {
    await page.getByRole('button', { name: '到部门看详情' }).first().click();
    await page.waitForURL(/\/forecast\?sku=/, { timeout: 15000 });
    const url = page.url();
    const sku = new URL(url).searchParams.get('sku');
    const asOf = new URL(url).searchParams.get('as_of');
    const ftext = await bodyText(page);
    record('T3-下钻URL带sku/as_of', Boolean(sku && asOf), `url=${url}`);
    record('T3-部门页定位SKU', ftext.includes(sku), `页面含SKU=${ftext.includes(sku)}`);
    const shot = path.join(ROOT, 'T4_forecast_drilldown.png');
    await page.screenshot({ path: shot, fullPage: true });
    results.screenshots.push(shot);
  } catch (e) {
    record('T3-下钻', false, `异常: ${e.message}`);
  }

  // 返回老板页再扫 DOM
  try {
    await page.goto(BOARD_URL, { waitUntil: 'domcontentloaded' });
    await page.getByText('全公司总量', { exact: true }).first().waitFor({ timeout: 30000 });
    const rescan = await domScan(page);
    results.returnScan = rescan;
    record('判据5-返回后DOM仍干净', rescan.controls.length === 0 && rescan.hits.length === 0,
      `控件=${JSON.stringify(rescan.controls)} 关键词命中=${JSON.stringify(rescan.hits)}`);
  } catch (e) {
    record('判据5-返回后扫描', false, `异常: ${e.message}`);
  }

  results.finishedAt = new Date().toISOString();
  await browser.close();
}

main().catch((e) => { results.errors.push(e.stack || e.message); console.error(e); })
  .finally(() => {
    fs.writeFileSync(path.join(ROOT, 'T4_browser_results.json'), JSON.stringify(results, null, 2));
    for (const child of children) { try { child.kill(); } catch (_) {} }
  });
