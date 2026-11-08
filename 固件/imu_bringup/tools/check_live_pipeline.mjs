// Observe real serial state, a new backend row, and the resulting Vue refresh.
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const runtime = 'D:/Espressif/local-integration/neckmonitor';
const evidence = path.join(runtime, 'evidence');
fs.mkdirSync(evidence, { recursive: true });
process.env.TEMP = path.join(runtime, 'tmp');
process.env.TMP = process.env.TEMP;
const require = createRequire(path.join(runtime, 'browser-tools/package.json'));
const { chromium } = require('playwright');
const result = { passed: false, started_at_utc: new Date().toISOString(),
  scope: 'Live USB preview and new real firmware report through local HTTP, SQLite and Vue refresh',
  device_id: 'neck-001', checks: [], errors: [], api_responses: [], console_errors: [], page_errors: [],
  mock_requests: [], forwarding_observations: [], risk_semantics_accepted: false };
let context;
const jobs = new Set();
function check(name, ok, details) {
  result.checks.push({ name, passed: Boolean(ok), details });
  if (!ok) result.errors.push(name);
}
async function status() {
  const response = await fetch('http://127.0.0.1:8765/status', { signal: AbortSignal.timeout(3000) });
  if (!response.ok) throw new Error(`Bridge status ${response.status}`);
  return response.json();
}
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
try {
  const profile = fs.mkdtempSync(path.join(evidence, 'live-browser-profile-'));
  result.profile = profile;
  context = await chromium.launchPersistentContext(profile, {
    executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    headless: true, viewport: { width: 1440, height: 1100 },
    locale: 'zh-CN', timezoneId: 'Asia/Shanghai', reducedMotion: 'reduce',
    args: ['--disable-background-networking', '--disable-component-update'],
  });
  const page = await context.newPage();
  page.on('console', msg => { if (msg.type() === 'error') result.console_errors.push(msg.text()); });
  page.on('pageerror', error => result.page_errors.push(error.message));
  page.on('request', request => {
    if (/\/mock\//.test(request.url())) result.mock_requests.push(request.url());
  });
  page.on('response', response => {
    if (!response.url().startsWith('http://127.0.0.1:8080/api/v1/')) return;
    const job = (async () => {
      try { result.api_responses.push({ url: response.url(), status: response.status(), body: await response.json(), at_utc: new Date().toISOString() }); }
      catch (error) { result.errors.push(`API JSON: ${error.message}`); }
    })();
    jobs.add(job);
    job.finally(() => jobs.delete(job));
  });
  await page.addInitScript(() => {
    window.__neckLiveStoredEvents = [];
    window.addEventListener('neckmonitor:report-stored', event => {
      window.__neckLiveStoredEvents.push({ detail: event.detail, at_utc: new Date().toISOString() });
    });
  });
  await page.goto('http://127.0.0.1:5173/', { waitUntil: 'domcontentloaded', timeout: 20000 });
  await page.waitForSelector('#neckmonitor-local-live', { timeout: 15000 });
  let first = await status();
  result.first_status = first;
  await pause(2200);
  let latest = await status();
  result.after_two_seconds = latest;
  check('Fresh real USB samples advance', latest.serial?.connected === true
    && latest.serial.last_sample_age_s < 2 && latest.sample?.uptime_us > first.sample?.uptime_us,
    { initial_uptime: first.sample?.uptime_us, latest_uptime: latest.sample?.uptime_us, serial: latest.serial });
  check('Valid calibrated angles originate on device', latest.calibration?.calibrated === true
    && latest.sample?.angle_valid === true && Number.isFinite(latest.sample.pitch_rel_deg)
    && Number.isFinite(latest.sample.roll_rel_deg), latest.sample);
  const firstTs = latest.report?.last_forwarded?.ts ?? 0;
  result.initial_report_ts = firstTs;
  console.log(JSON.stringify({ stage: 'waiting_for_next_real_report', initial_report_ts: firstTs }));
  const deadline = Date.now() + 95000;
  let observedNew = false;
  while (Date.now() < deadline) {
    latest = await status();
    const report = latest.report?.last_forwarded;
    if (report && report.ts > firstTs) {
      result.new_forwarded_report = report;
      result.forwarding_observations.push(latest);
      observedNew = true;
      break;
    }
    await pause(750);
  }
  check('A new firmware report is confirmed stored', observedNew, latest.report);
  if (observedNew) {
    const target = result.new_forwarded_report.ts;
    await page.waitForFunction(ts => window.__neckLiveStoredEvents.some(event => event.detail?.ts === ts), target, { timeout: 10000 });
    const refreshDeadline = Date.now() + 10000;
    while (Date.now() < refreshDeadline && !result.api_responses.some(r => r.url.includes('/device/neck-001/status') && r.body?.data?.latest_ts === target)) await pause(150);
    check('Vue refetches actual new device timestamp', result.api_responses.some(r => r.url.includes('/device/neck-001/status')
      && r.body?.data?.latest_ts === target && r.body?.code === 0), target);
    check('Stored event time is current', Math.abs(Date.now() / 1000 - target) < 120, target);
  }
  result.stored_events = await page.evaluate(() => window.__neckLiveStoredEvents);
  result.desktop_panel_text = await page.locator('#neckmonitor-local-live').innerText();
  check('Live pitch and roll appear in DOM', /°$/.test(await page.locator('#local-live-pitch').innerText())
    && /°$/.test(await page.locator('#local-live-roll').innerText()), result.desktop_panel_text);
  check('Current backend device still neck-001', await page.locator('.device-id').innerText() === 'neck-001');
  await page.screenshot({ path: path.join(evidence, 'live-desktop.png'), fullPage: true, animations: 'disabled' });
  await page.setViewportSize({ width: 390, height: 844 });
  await pause(800);
  check('Mobile live panel fits screen', await page.evaluate(() => document.documentElement.scrollWidth <= 391));
  check('Mobile preview is visible', await page.locator('#neckmonitor-local-live').isVisible());
  await page.screenshot({ path: path.join(evidence, 'live-mobile.png'), fullPage: true, animations: 'disabled' });
  check('No mock data requests', result.mock_requests.length === 0, result.mock_requests);
  check('No browser console or page errors', result.console_errors.length === 0 && result.page_errors.length === 0,
    { console: result.console_errors, page: result.page_errors });
} catch (error) { result.errors.push(error.stack || error.message); }
finally {
  while (jobs.size) await Promise.allSettled([...jobs]);
  if (context) await context.close();
  result.finished_at_utc = new Date().toISOString();
  result.passed = result.errors.length === 0;
  fs.writeFileSync(path.join(evidence, 'live-pipeline-browser-check.json'), JSON.stringify(result, null, 2), 'utf8');
  console.log(JSON.stringify({ passed: result.passed, checks: result.checks.length, errors: result.errors }));
  process.exitCode = result.passed ? 0 : 1;
}
