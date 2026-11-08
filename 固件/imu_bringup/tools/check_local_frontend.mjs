// Browser evidence for the isolated, loopback-only frontend integration copy.
// Network calls are observed as sent; this script does not intercept responses.
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const runtime = 'D:/Espressif/local-integration/neckmonitor';
const evidenceDir = path.join(runtime, 'evidence');
const baseURL = 'http://127.0.0.1:5173';
const apiOrigin = 'http://127.0.0.1:8080';
const outputPath = path.join(evidenceDir, 'frontend-browser-check.json');
const expectedDevice = 'neck-001';
const expectedFirmware = '0.2.0-bench';
const oldDemoDevice = '65a1b2c3d4e5f6a7b8c9d0e1_esp32c3';
const titles = ['今日姿态分布', '14 天趋势', '当前建议', '设备状态'];

fs.mkdirSync(evidenceDir, { recursive: true });
fs.mkdirSync(path.join(runtime, 'tmp'), { recursive: true });
process.env.TEMP = path.join(runtime, 'tmp');
process.env.TMP = process.env.TEMP;

const result = {
  passed: false,
  checked_at_utc: new Date().toISOString(),
  frontend_url: baseURL,
  api_origin: apiOrigin,
  device_id: expectedDevice,
  scope: 'Real browser rendering of local REST responses from historical device-report replay',
  risk_semantics_accepted: false,
  limitations: [
    'Historical class=3 bench data does not validate posture classification or risk statistics.',
    'Does not verify live device-to-backend forwarding or Redis online state.',
    'Feedback submission and the undefined group overview are not exercised.',
    'A zero daily duration is expected for non-wear data; it is not a risk-accuracy result.',
  ],
  checks: [],
  errors: [],
  requests: [],
  api_exchanges: [],
  console_errors: [],
  page_errors: [],
  failed_requests: [],
  viewports: {},
};

function check(name, passed, details) {
  result.checks.push({ name, passed: Boolean(passed), details });
  if (!passed) result.errors.push(name);
}

function endpointFor(url) {
  if (url.pathname === '/api/v1/report/daily') return 'daily';
  if (url.pathname === '/api/v1/report/trend') return 'trend';
  if (url.pathname === '/api/v1/advice') return 'advice';
  if (url.pathname === `/api/v1/device/${expectedDevice}/status`) return 'device';
  return null;
}

const pendingResponses = new Set();
const exchangeByRequest = new WeakMap();
let currentViewport = 'desktop';
let context;

function observePage(page, viewportName) {
  page.on('console', message => {
    if (message.type() === 'error') {
      result.console_errors.push({ viewport: viewportName, text: message.text(), location: message.location() });
    }
  });
  page.on('pageerror', error => {
    result.page_errors.push({ viewport: viewportName, message: error.message, stack: error.stack });
  });
}

async function settleCapturedResponses() {
  while (pendingResponses.size) {
    await Promise.allSettled([...pendingResponses]);
  }
}

async function checkViewport(page, name, width, height) {
  currentViewport = name;
  observePage(page, name);
  await page.setViewportSize({ width, height });
  await page.goto(baseURL, { waitUntil: 'domcontentloaded', timeout: 20000 });
  await page.waitForSelector('.personal-view', { state: 'visible', timeout: 15000 });
  // loadAll removes the loading skeleton only after all four actual fetches settle.
  await page.waitForFunction(() => !document.querySelector('.personal-view .sk'), undefined, { timeout: 15000 });
  await settleCapturedResponses();
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });

  const dom = await page.evaluate(() => {
    const card = document.querySelector('.device-card');
    const visible = element => {
      const box = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return style.display !== 'none' && style.visibility !== 'hidden' && box.width > 0 && box.height > 0;
    };
    return {
      body_text: document.body.innerText,
      heading_texts: [...document.querySelectorAll('.personal-view .card-title')].map(el => el.innerText.trim()),
      visible_card_count: [...document.querySelectorAll('.personal-view section.card')].filter(visible).length,
      status_notices: [...document.querySelectorAll('[role="status"]')].map(el => ({ text: el.innerText, visible: visible(el) })),
      device_text: card?.innerText ?? null,
      device_id: card?.querySelector('.device-id')?.innerText ?? null,
      firmware_text: card?.querySelector('.metric-value.fw')?.innerText ?? null,
      battery_text: card?.querySelector('.metric .metric-value')?.innerText ?? null,
      battery_progressbars: card?.querySelectorAll('[role="progressbar"]').length ?? 0,
      device_status: card?.querySelector('.device-status')?.innerText ?? null,
      mock_badge: document.querySelector('.meta-badge')?.innerText ?? null,
      partial_error: document.querySelector('.partial-warn')?.innerText ?? null,
      global_error: document.querySelector('.error-text')?.innerText ?? null,
      inner_width: window.innerWidth,
      scroll_width: document.documentElement.scrollWidth,
      body_scroll_width: document.body.scrollWidth,
      card_bounds: [...document.querySelectorAll('.personal-view section.card')].map(el => {
        const rect = el.getBoundingClientRect();
        return { title: el.querySelector('h2')?.innerText, left: rect.left, right: rect.right, width: rect.width, height: rect.height };
      }),
    };
  });

  result.viewports[name] = { width, height, dom };
  check(`${name}: four main cards rendered`, dom.visible_card_count === 4
    && titles.every(title => dom.heading_texts.some(text => text.includes(title))), dom.heading_texts);
  check(`${name}: historical replay notice visible`, dom.status_notices.some(notice => notice.visible
    && /历史/.test(notice.text) && /真机/.test(notice.text) && /回放/.test(notice.text)), dom.status_notices);
  check(`${name}: no mock badge or module error`, !dom.mock_badge && !dom.partial_error && !dom.global_error,
    { mock: dom.mock_badge, partial: dom.partial_error, global: dom.global_error });
  check(`${name}: actual device and firmware rendered`, dom.device_id === expectedDevice
    && dom.firmware_text === `v${expectedFirmware}`, { device: dom.device_id, firmware: dom.firmware_text });
  check(`${name}: battery is unmeasured`, /^(未测量|--|—)$/.test(dom.battery_text ?? '')
    && !/255\s*%/.test(dom.device_text ?? '') && dom.battery_progressbars === 0,
    { battery: dom.battery_text, progressbars: dom.battery_progressbars });
  check(`${name}: offline state is rendered`, dom.device_status === '离线', dom.device_status);
  check(`${name}: no horizontal overflow`, dom.scroll_width <= width + 1
    && dom.body_scroll_width <= width + 1, { inner_width: dom.inner_width, scroll_width: dom.scroll_width, body_scroll_width: dom.body_scroll_width });

  if (name === 'mobile') {
    for (const title of titles) {
      const heading = page.locator('.personal-view .card-title').filter({ hasText: title }).first();
      await heading.scrollIntoViewIfNeeded();
      check(`mobile: ${title} can be reached`, await heading.isVisible());
    }
  }
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
  const screenshotPath = path.join(evidenceDir, `frontend-${name}.png`);
  await page.screenshot({ path: screenshotPath, fullPage: true, animations: 'disabled' });
  result.viewports[name].screenshot = screenshotPath;
}

try {
  const require = createRequire(path.join(runtime, 'browser-tools', 'package.json'));
  const { chromium } = require('playwright');
  const userDataDir = fs.mkdtempSync(path.join(evidenceDir, 'browser-profile-'));
  result.browser_user_data_dir = userDataDir;
  context = await chromium.launchPersistentContext(userDataDir, {
    executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    headless: true,
    viewport: { width: 1440, height: 1000 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    args: ['--disable-extensions', '--disable-background-networking', '--disable-component-update'],
  });

  context.on('request', request => {
    const record = { viewport: currentViewport, method: request.method(), url: request.url(), resource_type: request.resourceType() };
    result.requests.push(record);
    const url = new URL(request.url());
    if (url.pathname.startsWith('/api/v1/')) {
      const exchange = { ...record, endpoint: endpointFor(url), request_body: request.postData(), response: null };
      result.api_exchanges.push(exchange);
      exchangeByRequest.set(request, exchange);
    }
  });
  context.on('requestfailed', request => {
    result.failed_requests.push({ viewport: currentViewport, method: request.method(), url: request.url(), failure: request.failure() });
  });
  context.on('response', response => {
    const exchange = exchangeByRequest.get(response.request());
    if (!exchange) return;
    const job = (async () => {
      exchange.response = { http_status: response.status(), body: null };
      try {
        const text = await response.text();
        exchange.response.body = JSON.parse(text);
      } catch (error) {
        exchange.response.error = error.message;
      }
    })();
    pendingResponses.add(job);
    job.finally(() => pendingResponses.delete(job));
  });

  const desktop = await context.newPage();
  await checkViewport(desktop, 'desktop', 1440, 1000);
  await desktop.close();
  const mobile = await context.newPage();
  await checkViewport(mobile, 'mobile', 390, 844);
  await settleCapturedResponses();

  for (const viewport of ['desktop', 'mobile']) {
    const exchanges = result.api_exchanges.filter(item => item.viewport === viewport);
    check(`${viewport}: all four REST endpoints requested`, ['daily', 'trend', 'advice', 'device']
      .every(endpoint => exchanges.some(item => item.endpoint === endpoint)), exchanges.map(item => item.url));
  }
  for (const exchange of result.api_exchanges) {
    const url = new URL(exchange.url);
    const allowedKeys = exchange.endpoint === 'daily' ? ['device_id', 'date']
      : exchange.endpoint === 'trend' ? ['device_id', 'days']
        : exchange.endpoint === 'advice' ? ['device_id'] : [];
    const queryKeys = [...url.searchParams.keys()];
    const deviceMatches = exchange.endpoint === 'device'
      ? url.pathname === `/api/v1/device/${expectedDevice}/status`
      : url.searchParams.get('device_id') === expectedDevice;
    const queryValid = queryKeys.every(key => allowedKeys.includes(key))
      && new Set(queryKeys).size === queryKeys.length
      && (exchange.endpoint !== 'trend' || url.searchParams.get('days') === '14');
    check(`${exchange.viewport}: valid ${exchange.endpoint ?? 'unexpected'} request`, exchange.method === 'GET'
      && url.origin === apiOrigin && exchange.endpoint !== null && deviceMatches && queryValid, exchange.url);
    const body = exchange.response?.body;
    check(`${exchange.viewport}: ${exchange.endpoint} response succeeds`, exchange.response?.http_status === 200
      && body?.code === 0, exchange.response);
    if (exchange.endpoint === 'device') {
      check(`${exchange.viewport}: device response matches replay`, body?.data?.device_id === expectedDevice
        && body.data.battery === 255 && body.data.fw_ver === expectedFirmware
        && body.data.online === false, body?.data);
    } else if (body?.data && Object.hasOwn(body.data, 'device_id')) {
      check(`${exchange.viewport}: ${exchange.endpoint} response device matches`, body.data.device_id === expectedDevice, body.data.device_id);
    }
  }
  check('No mock data requested', result.requests.every(item => !/(?:^|\/)mock(?:\/|\.|$)/i.test(new URL(item.url).pathname)));
  check('No old demonstration device requested', result.requests.every(item => !item.url.includes(oldDemoDevice)));
  check('No browser console errors', result.console_errors.length === 0, result.console_errors);
  check('No uncaught browser errors', result.page_errors.length === 0, result.page_errors);
  check('No failed network requests', result.failed_requests.length === 0, result.failed_requests);
} catch (error) {
  result.errors.push(error.stack || error.message);
} finally {
  await settleCapturedResponses();
  if (context) {
    try { await context.close(); } catch (error) { result.errors.push(`Browser close: ${error.message}`); }
  }
  result.passed = result.errors.length === 0;
  fs.writeFileSync(outputPath, `${JSON.stringify(result, null, 2)}\n`, 'utf8');
  console.log(JSON.stringify({ passed: result.passed, evidence: outputPath, api_exchanges: result.api_exchanges.length, errors: result.errors }));
  process.exitCode = result.passed ? 0 : 1;
}
