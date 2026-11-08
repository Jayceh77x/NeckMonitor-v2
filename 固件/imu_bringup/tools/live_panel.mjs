// B's local breadboard preview. This file never supplies data to C's risk cards.
const BRIDGE = 'http://127.0.0.1:8765';
const PANEL_ID = 'neckmonitor-local-live';

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function finite(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

function formatted(value, digits = 2, suffix = '') {
  return finite(value) ? `${value.toFixed(digits)}${suffix}` : '—';
}

function dateText(value) {
  if (!value) return '尚无核验入库记录';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '时间不可用' : date.toLocaleString('zh-CN', { hour12: false });
}

function mount() {
  if (document.getElementById(PANEL_ID)) return;
  const app = document.getElementById('app');
  if (!app) return;
  const style = node('style');
  style.textContent = `
    #${PANEL_ID}{box-sizing:border-box;max-width:1100px;margin:16px auto;padding:18px;
      border:1px solid #3b82f6;border-radius:14px;background:#101f35;color:#e2e8f0;
      font:14px/1.55 system-ui,sans-serif;overflow-wrap:anywhere}
    #${PANEL_ID} *{box-sizing:border-box}
    #${PANEL_ID} h2{margin:0;font-size:19px;color:#f8fafc}
    #${PANEL_ID} p{margin:6px 0}
    #${PANEL_ID} .live-muted{color:#a8b7cd;font-size:12px}
    #${PANEL_ID} .live-status{color:#93c5fd;margin-top:10px}
    #${PANEL_ID} .live-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:14px 0}
    #${PANEL_ID} .live-value{background:#0b1525;border-radius:9px;padding:12px}
    #${PANEL_ID} .live-label{display:block;font-size:12px;color:#a8b7cd}
    #${PANEL_ID} .live-number{display:block;font-size:28px;font-weight:650;color:#eaf3ff;font-variant-numeric:tabular-nums}
    #${PANEL_ID} .live-actions{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-top:12px}
    #${PANEL_ID} button{min-height:42px;padding:9px 16px;border:1px solid #60a5fa;border-radius:8px;background:#1d4ed8;color:white;font:600 14px system-ui;cursor:pointer}
    #${PANEL_ID} button:disabled{opacity:.55;cursor:wait}
    #${PANEL_ID} button:focus-visible{outline:3px solid #fbbf24;outline-offset:3px}
    #${PANEL_ID} svg{display:block;width:100%;height:100px;background:#0b1525;border-radius:8px}
    #${PANEL_ID} .live-error{color:#fbbf24}
    @media(max-width:600px){#${PANEL_ID}{margin:12px 10px;padding:14px}#${PANEL_ID} h2{font-size:17px}#${PANEL_ID} .live-number{font-size:24px}}
  `;
  document.head.append(style);
  const panel = node('section');
  panel.id = PANEL_ID;
  panel.setAttribute('aria-label', '本地面包板实时预览');
  panel.append(node('h2', '面包板实时预览 · neck-001'));
  panel.append(node('p', '非佩戴台架测试：显示相对开机校准位置的模块角度，不代表人体颈椎角度。', 'live-muted'));
  const status = node('p', '正在连接本地串口服务…', 'live-status');
  status.id = 'local-live-serial-status';
  status.setAttribute('role', 'status');
  const calibration = node('p', '校准：等待样本');
  calibration.id = 'local-live-calibration';
  panel.append(status, calibration);
  const grid = node('div', undefined, 'live-grid');
  const values = {};
  for (const [key, label] of [['pitch', 'Pitch · 相对俯仰'], ['roll', 'Roll · 相对横滚']]) {
    const card = node('div', undefined, 'live-value');
    values[key] = node('span', '—', 'live-number');
    values[key].id = `local-live-${key}`;
    card.append(node('span', label, 'live-label'), values[key]);
    grid.append(card);
  }
  panel.append(grid);
  const acceleration = node('p', '加速度 X / Y / Z：— / — / — g', 'live-muted');
  acceleration.id = 'local-live-acceleration';
  panel.append(acceleration);

  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('viewBox', '0 0 600 100');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', '最近 30 秒有效角度轨迹，蓝色俯仰，绿色横滚，垂直范围正负 90 度');
  const baseline = document.createElementNS(svgNS, 'line');
  for (const [key, value] of Object.entries({ x1: '0', x2: '600', y1: '50', y2: '50', stroke: '#334155' })) baseline.setAttribute(key, value);
  svg.append(baseline);
  const traces = ['#60a5fa', '#34d399'].map((color) => {
    const path = document.createElementNS(svgNS, 'path');
    path.setAttribute('fill', 'none');
    path.setAttribute('stroke', color);
    path.setAttribute('stroke-width', '2');
    svg.append(path);
    return path;
  });
  panel.append(svg, node('p', '最近 30 秒 · 蓝：Pitch / 绿：Roll · ±90° 显示范围；数据中断处留空。', 'live-muted'));
  const stored = node('p', '最后成功入库：尚无核验入库记录');
  stored.id = 'local-live-last-stored';
  const count = node('p', '累计核验入库：0 条', 'live-muted');
  count.id = 'local-live-forwarded-count';
  panel.append(stored, count);
  const actions = node('div', undefined, 'live-actions');
  const sync = node('button', '立即同步一次');
  sync.id = 'local-live-sync';
  sync.type = 'button';
  const syncStatus = node('span', '手动同步需校准完成和 5 秒有效窗口；硬件请求间隔至少 65 秒。', 'live-muted');
  syncStatus.id = 'local-live-sync-status';
  syncStatus.setAttribute('role', 'status');
  actions.append(sync, syncStatus);
  const error = node('p', '', 'live-error');
  error.id = 'local-live-error';
  panel.append(actions, error, node('p', '上方为串口实时预览；下方看板读取后端已入库记录，新记录成功入库后自动刷新。设备卡的云端在线状态独立显示。', 'live-muted'));
  app.before(panel);

  let latest = null;
  let previousStoredTs;
  let haveInitialState = false;
  let requesting = false;
  let stopped = false;
  let history = [];

  function chart(pitch, roll) {
    const now = Date.now();
    history.push({ at: now, pitch, roll });
    history = history.filter((point) => now - point.at <= 30000).slice(-65);
    for (const [index, key] of ['pitch', 'roll'].entries()) {
      let path = '';
      let connected = false;
      let priorAt = 0;
      for (const point of history) {
        if (!finite(point[key])) { connected = false; continue; }
        const x = 600 - ((now - point.at) / 30000) * 600;
        const y = 50 - Math.max(-90, Math.min(90, point[key])) / 90 * 45;
        path += `${connected && point.at - priorAt < 2000 ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)} `;
        connected = true;
        priorAt = point.at;
      }
      traces[index].setAttribute('d', path);
    }
  }

  function render(data) {
    latest = data;
    const serial = data.serial || {};
    const cal = data.calibration || {};
    const report = data.report || {};
    const sample = data.sample;
    const fresh = serial.connected === true && finite(serial.last_sample_age_s)
      && serial.last_sample_age_s >= 0 && serial.last_sample_age_s <= 2;
    const valid = fresh && cal.calibrated === true && sample?.angle_valid === true;
    const pitch = valid && finite(sample.pitch_rel_deg) ? sample.pitch_rel_deg : null;
    const roll = valid && finite(sample.roll_rel_deg) ? sample.roll_rel_deg : null;
    status.textContent = serial.connected
      ? `串口已连接 ${serial.port || ''}${fresh ? ' · 正在接收真机样本' : ' · 样本已超时，等待恢复'}`
      : `串口未连接${serial.port ? ` · ${serial.port}` : ''}；请接好 USB 数据线`;
    const required = finite(cal.required_s) ? cal.required_s : 30;
    const progress = finite(cal.progress_s) ? Math.max(0, Math.min(required, cal.progress_s)) : 0;
    calibration.textContent = cal.calibrated
      ? `静止校准已完成 · ${fresh ? '可缓慢倾斜模块观察角度' : '等待有效样本'}`
      : `静止校准 ${progress.toFixed(1)} / ${required.toFixed(0)} 秒 · 请把模块放稳，移动会重新计时`;
    values.pitch.textContent = formatted(pitch, 2, '°');
    values.roll.textContent = formatted(roll, 2, '°');
    acceleration.textContent = `加速度 X / Y / Z：${formatted(fresh && sample ? sample.ax_g : null, 3)} / ${formatted(fresh && sample ? sample.ay_g : null, 3)} / ${formatted(fresh && sample ? sample.az_g : null, 3)} g`;
    chart(pitch, roll);
    stored.textContent = `最后成功入库：${dateText(report.last_forwarded?.stored_at_utc)}`;
    count.textContent = `累计核验入库：${Number.isInteger(report.forwarded_count) ? report.forwarded_count : 0} 条（含已保存的联调记录）`;
    error.textContent = [serial.last_error, report.last_error].filter(Boolean).join('；');
    if (report.pending) {
      syncStatus.textContent = cal.calibrated
        ? '同步已排队：等待有效统计窗口、联网或请求间隔，到条件满足后发送。'
        : '同步已排队：请先保持模块静止完成 30 秒校准。';
    } else if (!requesting) {
      syncStatus.textContent = '可手动同步一条真实报文；硬件请求间隔至少 65 秒。';
    }
    sync.disabled = requesting || report.pending === true;
    const currentTs = report.last_forwarded?.ts;
    if (haveInitialState && currentTs !== undefined && currentTs !== previousStoredTs) {
      window.dispatchEvent(new CustomEvent('neckmonitor:report-stored', { detail: report.last_forwarded }));
    }
    if (currentTs !== undefined) previousStoredTs = currentTs;
    haveInitialState = true;
  }

  function unavailable() {
    latest = null;
    status.textContent = '本地串口服务未连接；请启动实时联调工具。';
    calibration.textContent = '校准：等待本地串口服务恢复';
    values.pitch.textContent = '—';
    values.roll.textContent = '—';
    acceleration.textContent = '加速度 X / Y / Z：— / — / — g';
    chart(null, null);
    stored.textContent = '最后成功入库：服务未连接，状态暂不可查';
    count.textContent = '累计核验入库：—';
    sync.disabled = requesting;
    syncStatus.textContent = '连接恢复后可手动同步；下方历史数据仍可浏览。';
    error.textContent = '';
  }

  async function getJSON(path, options = {}) {
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 1800);
    try {
      const response = await fetch(`${BRIDGE}${path}`, { ...options, cache: 'no-store', signal: controller.signal });
      const data = await response.json();
      if (!response.ok) throw new Error(data.message || data.error || `本地服务返回 ${response.status}`);
      return data;
    } finally { window.clearTimeout(timeout); }
  }

  sync.addEventListener('click', async () => {
    if (requesting) return;
    requesting = true;
    sync.disabled = true;
    syncStatus.textContent = '正在提交同步请求…';
    try {
      const result = await getJSON('/sync', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
      syncStatus.textContent = result.message || '同步已排队：等待校准、统计窗口或请求间隔。';
    } catch (failure) {
      syncStatus.textContent = `同步请求未完成：${failure.message}`;
    } finally {
      requesting = false;
      sync.disabled = latest?.report?.pending === true;
    }
  });

  async function poll() {
    const started = Date.now();
    try {
      const data = await getJSON('/status');
      if (data.schema_version !== 1 || data.device_id !== 'neck-001') throw new Error('不支持的联调状态');
      render(data);
    } catch { unavailable(); }
    if (!stopped) window.setTimeout(poll, Math.max(0, 500 - (Date.now() - started)));
  }
  window.addEventListener('pagehide', () => { stopped = true; }, { once: true });
  poll();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount, { once: true });
else mount();
