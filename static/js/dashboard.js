'use strict';

// ── Constants ─────────────────────────────────────────────────────────────────

const SETTLEMENT_POINTS = [
  'HB_HUBAVG','HB_NORTH','HB_SOUTH','HB_WEST',
  'HB_HOUSTON','HB_PAN','LZ_NORTH','LZ_SOUTH','LZ_WEST','LZ_HOUSTON',
];

const SP_COLOR = {
  HB_HUBAVG:  '#3b82f6',
  HB_NORTH:   '#22c55e',
  HB_SOUTH:   '#f59e0b',
  HB_WEST:    '#a78bfa',
  HB_HOUSTON: '#ec4899',
  HB_PAN:     '#06b6d4',
  LZ_NORTH:   '#84cc16',
  LZ_SOUTH:   '#fb923c',
  LZ_WEST:    '#e879f9',
  LZ_HOUSTON: '#f43f5e',
};

// ── State ─────────────────────────────────────────────────────────────────────

let chart       = null;
let ws          = null;
let wsReconnect = null;
let chartWindow = 24;          // hours

/** { sp: [{ x: Date, y: number }] } */
const historyBySP = {};

/** { sp: { price, interval_ending } } */
const currentPrices = {};

/** history for 1h-change calculation: { sp: [ { interval_ending, price } ] } */
const rawHistory = {};

/** { sp: boolean } — which lines are visible on chart */
const chartVisible = { HB_HUBAVG: true };

let alertsData       = [];
let alertEventsLocal = [];

// ── Utilities ─────────────────────────────────────────────────────────────────

function fmtPrice(v) {
  if (v === null || v === undefined) return '--';
  const abs = Math.abs(v);
  const s = abs >= 1000 ? abs.toFixed(0) : abs.toFixed(2);
  return (v < 0 ? '-$' : '$') + s;
}

function priceTier(p) {
  if (p <    0) return 'neg';
  if (p <   50) return 'normal';
  if (p <  100) return 'med';
  if (p <  200) return 'high';
  if (p <  500) return 'alert';
  return 'spike';
}

function fmtTs(isoStr) {
  const d = new Date(isoStr);
  return d.toLocaleTimeString('en-US', {
    timeZone: 'America/Chicago',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
  }) + ' CST';
}

function fmtTsShort(isoStr) {
  const d = new Date(isoStr);
  return d.toLocaleTimeString('en-US', {
    timeZone: 'America/Chicago',
    hour: '2-digit', minute: '2-digit', hour12: false,
  });
}

function get1hChange(sp) {
  const pts = rawHistory[sp];
  if (!pts || pts.length < 2) return null;
  const cur = currentPrices[sp];
  if (!cur) return null;

  const target = Date.now() - 60 * 60 * 1000;
  let best = null, bestDiff = Infinity;
  for (const p of pts) {
    const diff = Math.abs(new Date(p.interval_ending).getTime() - target);
    if (diff < bestDiff) { bestDiff = diff; best = p; }
  }
  if (!best || Math.abs(best.price) < 0.01) return null;
  return ((cur.price - best.price) / Math.abs(best.price)) * 100;
}

// ── Clock ─────────────────────────────────────────────────────────────────────

function updateClock() {
  document.getElementById('clock').textContent =
    new Date().toLocaleTimeString('en-US', {
      timeZone: 'America/Chicago',
      hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
    }) + ' CST';
}
setInterval(updateClock, 1000);
updateClock();

// ── Chart ─────────────────────────────────────────────────────────────────────

function initChart() {
  const ctx = document.getElementById('price-chart').getContext('2d');
  chart = new Chart(ctx, {
    type: 'line',
    data: { datasets: SETTLEMENT_POINTS.map(sp => ({
      label: sp,
      data: [],
      borderColor: SP_COLOR[sp],
      backgroundColor: SP_COLOR[sp] + '18',
      borderWidth: sp === 'HB_HUBAVG' ? 2.5 : 1.5,
      pointRadius: 0,
      pointHoverRadius: 4,
      tension: 0.2,
      hidden: !chartVisible[sp],
    })) },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: {
          type: 'time',
          time: { unit: 'hour', displayFormats: { hour: 'HH:mm' } },
          grid:  { color: '#1a2840' },
          ticks: { color: '#6b8099', maxTicksLimit: 7 },
        },
        y: {
          grid:  { color: '#1a2840' },
          ticks: {
            color: '#6b8099',
            callback: v => `$${v >= 1000 ? (v/1000).toFixed(1)+'k' : v.toFixed(0)}`,
          },
          title: { display: true, text: '$/MWh', color: '#6b8099', font: { size: 11 } },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#0f1929',
          borderColor:      '#1a2840',
          borderWidth: 1,
          titleColor: '#6b8099',
          bodyColor:  '#dde5f0',
          callbacks: {
            title: items => fmtTsShort(items[0].parsed.x),
            label: ctx => ` ${ctx.dataset.label}: ${fmtPrice(ctx.parsed.y)}`,
          },
        },
      },
    },
  });
}

function setChartWindow(hours) {
  chartWindow = parseInt(hours);
  rebuildChartData();
  chart.update('none');
}

function rebuildChartData() {
  const cutoff = Date.now() - chartWindow * 3600 * 1000;
  for (const ds of chart.data.datasets) {
    const pts = historyBySP[ds.label] || [];
    ds.data = pts.filter(p => p.x.getTime() >= cutoff);
  }
}

function pushChartPoints(newPoints) {
  const cutoff = Date.now() - chartWindow * 3600 * 1000;
  for (const rec of newPoints) {
    const ds = chart.data.datasets.find(d => d.label === rec.settlement_point);
    if (!ds) continue;
    const pt = { x: new Date(rec.interval_ending), y: rec.price };
    ds.data.push(pt);
    ds.data = ds.data.filter(p => p.x.getTime() >= cutoff);
  }
  chart.update('none');
}

function toggleSP(sp) {
  chartVisible[sp] = !chartVisible[sp];
  const ds = chart.data.datasets.find(d => d.label === sp);
  if (ds) { ds.hidden = !chartVisible[sp]; chart.update('none'); }
  renderSPTable();
}

// ── Settlement point table ────────────────────────────────────────────────────

function renderSPTable() {
  const tbody = document.getElementById('sp-tbody');
  tbody.innerHTML = '';
  for (const sp of SETTLEMENT_POINTS) {
    const cur = currentPrices[sp];
    const price = cur ? cur.price : null;
    const tier = price !== null ? priceTier(price) : 'normal';
    const chg  = get1hChange(sp);
    const visible = !!chartVisible[sp];

    const tr = document.createElement('tr');
    tr.className = `tier-${tier}${visible ? ' active' : ''}`;
    tr.onclick = () => toggleSP(sp);

    let chgHtml = '<td class="sp-chg chg-flat">—</td>';
    if (chg !== null) {
      const cls = chg > 0.5 ? 'chg-up' : chg < -0.5 ? 'chg-down' : 'chg-flat';
      const arrow = chg > 0.5 ? '▲' : chg < -0.5 ? '▼' : '▶';
      chgHtml = `<td class="sp-chg ${cls}">${arrow} ${Math.abs(chg).toFixed(1)}%</td>`;
    }

    tr.innerHTML = `
      <td><span class="sp-swatch" style="color:${SP_COLOR[sp]}">&#11044;</span></td>
      <td class="sp-name">${sp}</td>
      <td class="sp-price">${fmtPrice(price)}</td>
      ${chgHtml}
    `;
    tbody.appendChild(tr);
  }
}

// ── Stats cards ───────────────────────────────────────────────────────────────

function updateStats(stats) {
  const hub = currentPrices['HB_HUBAVG'];
  if (hub) {
    const el = document.getElementById('stat-hub');
    el.textContent = fmtPrice(hub.price);
    const card = document.getElementById('card-hub');
    card.querySelectorAll('*').forEach(e => e.style.removeProperty('color'));
    if (hub.price >= 500) el.style.color = '#dc2626';
    else if (hub.price >= 200) el.style.color = '#ea580c';
    else if (hub.price >= 100) el.style.color = '#ca8a04';
    else if (hub.price < 0)   el.style.color = '#7c3aed';
    else                       el.style.removeProperty('color');
  }
  if (stats.min_price !== null && stats.min_price !== undefined)
    document.getElementById('stat-low').textContent  = fmtPrice(stats.min_price);
  if (stats.max_price !== null && stats.max_price !== undefined)
    document.getElementById('stat-high').textContent = fmtPrice(stats.max_price);
  if (stats.avg_price !== null && stats.avg_price !== undefined)
    document.getElementById('stat-avg').textContent  = fmtPrice(stats.avg_price);
}

function updateAlertCount() {
  document.getElementById('stat-alerts').textContent = alertsData.length;
}

// ── Alert list ────────────────────────────────────────────────────────────────

function renderAlerts() {
  const container = document.getElementById('alert-list');
  if (!alertsData.length) {
    container.innerHTML = '<div class="empty-state">No alerts configured</div>';
    updateAlertCount();
    return;
  }
  container.innerHTML = '';
  for (const a of alertsData) {
    const div = document.createElement('div');
    div.className = `alert-item${a.enabled ? '' : ' disabled'}`;
    div.dataset.id = a.id;
    const detail = `${a.settlement_point} ${a.condition} $${a.threshold}/MWh · cooldown ${a.cooldown_minutes}m`;
    div.innerHTML = `
      <div class="alert-item-info">
        <span class="alert-item-name">${esc(a.name)}</span>
        <span class="alert-item-detail">${esc(detail)}</span>
      </div>
      <div class="alert-item-actions">
        <button class="btn btn-toggle ${a.enabled ? 'on' : 'off'}"
          onclick="toggleAlertEnabled(${a.id}, event)">${a.enabled ? 'ON' : 'OFF'}</button>
        <button class="btn btn-del" onclick="deleteAlert(${a.id}, event)" title="Delete">✕</button>
      </div>
    `;
    container.appendChild(div);
  }
  updateAlertCount();
}

// ── Alert event log ───────────────────────────────────────────────────────────

function renderEventLog(events) {
  const container = document.getElementById('event-log');
  if (!events.length) {
    container.innerHTML = '<div class="empty-state">No alerts triggered yet</div>';
    return;
  }
  container.innerHTML = '';
  for (const e of events) {
    const div = document.createElement('div');
    div.className = `event-item cond-${e.condition}`;
    const priceClass = e.condition === 'above' ? 'above' : 'below';
    const verb = e.condition === 'above' ? 'exceeded' : 'fell below';
    div.innerHTML = `
      <div class="event-time">${fmtTs(e.triggered_at)}</div>
      <div class="event-name">${esc(e.alert_name)}</div>
      <div class="event-detail">
        ${esc(e.settlement_point)}&nbsp;
        <span class="event-price ${priceClass}">${fmtPrice(e.price)}</span>
        &nbsp;${verb} threshold ${fmtPrice(e.threshold)}
      </div>
    `;
    container.appendChild(div);
  }
}

function prependEvent(event) {
  alertEventsLocal.unshift(event);
  renderEventLog(alertEventsLocal);
}

// ── SP dropdown helper ────────────────────────────────────────────────────────

function populateSPDropdown() {
  const sel = document.getElementById('f-sp');
  sel.innerHTML = SETTLEMENT_POINTS.map(
    sp => `<option value="${sp}">${sp}</option>`
  ).join('');
}

// ── Alert CRUD ────────────────────────────────────────────────────────────────

async function submitAlert(e) {
  e.preventDefault();
  const body = {
    name:             document.getElementById('f-name').value.trim(),
    settlement_point: document.getElementById('f-sp').value,
    condition:        document.getElementById('f-cond').value,
    threshold:        parseFloat(document.getElementById('f-threshold').value),
    cooldown_minutes: parseInt(document.getElementById('f-cooldown').value) || 15,
    enabled: 1,
  };
  try {
    const res = await fetch('/api/alerts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await res.text());
    const created = await res.json();
    alertsData.unshift(created);
    renderAlerts();
    document.getElementById('alert-form').reset();
    toast('Alert created', `"${created.name}" is now active`, 'success');
  } catch (err) {
    toast('Create failed', err.message, 'error');
  }
}

async function toggleAlertEnabled(id, e) {
  e.stopPropagation();
  const alert = alertsData.find(a => a.id === id);
  if (!alert) return;
  const updated = { ...alert, enabled: alert.enabled ? 0 : 1 };
  try {
    const res = await fetch(`/api/alerts/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(updated),
    });
    if (!res.ok) throw new Error(await res.text());
    Object.assign(alert, await res.json());
    renderAlerts();
  } catch (err) {
    toast('Update failed', err.message, 'error');
  }
}

async function deleteAlert(id, e) {
  e.stopPropagation();
  if (!confirm('Delete this alert?')) return;
  try {
    const res = await fetch(`/api/alerts/${id}`, { method: 'DELETE' });
    if (!res.ok) throw new Error(await res.text());
    alertsData = alertsData.filter(a => a.id !== id);
    renderAlerts();
    toast('Alert deleted', '', 'info');
  } catch (err) {
    toast('Delete failed', err.message, 'error');
  }
}

// ── WebSocket ─────────────────────────────────────────────────────────────────

function connect() {
  clearTimeout(wsReconnect);
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  ws = new WebSocket(`${proto}//${location.host}/ws`);

  ws.onopen = () => {
    setConnStatus(true);
  };

  ws.onmessage = ({ data }) => {
    try { handleMessage(JSON.parse(data)); }
    catch (e) { console.error('WS parse error', e); }
  };

  ws.onclose = () => {
    setConnStatus(false);
    wsReconnect = setTimeout(connect, 4000);
  };

  ws.onerror = () => ws.close();
}

function setConnStatus(connected) {
  const dot   = document.getElementById('conn-dot');
  const label = document.getElementById('conn-label');
  dot.className   = 'status-dot ' + (connected ? 'connected' : 'disconnected');
  label.textContent = connected ? 'Live' : 'Reconnecting…';
}

function handleMessage(msg) {
  switch (msg.type) {

    case 'initial_data': {
      // Populate raw history
      for (const rec of msg.history) {
        if (!rawHistory[rec.settlement_point]) rawHistory[rec.settlement_point] = [];
        rawHistory[rec.settlement_point].push(rec);
      }
      // Build chart history
      for (const sp of SETTLEMENT_POINTS) {
        const pts = (rawHistory[sp] || []).map(r => ({
          x: new Date(r.interval_ending), y: r.price,
        }));
        historyBySP[sp] = pts;
      }
      rebuildChartData();
      chart.update('none');

      // Current prices
      for (const p of msg.current) currentPrices[p.settlement_point] = p;

      updateStats(msg.stats);
      renderSPTable();

      alertsData       = msg.alerts || [];
      alertEventsLocal = msg.alert_events || [];
      renderAlerts();
      renderEventLog(alertEventsLocal);

      if (msg.demo_mode) document.getElementById('demo-badge').style.display = 'block';

      document.getElementById('last-update').textContent = fmtTsShort(new Date().toISOString());
      break;
    }

    case 'price_update': {
      for (const p of msg.prices) currentPrices[p.settlement_point] = p;
      // Update raw history
      for (const p of msg.new_points) {
        if (!rawHistory[p.settlement_point]) rawHistory[p.settlement_point] = [];
        rawHistory[p.settlement_point].push(p);
        if (!historyBySP[p.settlement_point]) historyBySP[p.settlement_point] = [];
        historyBySP[p.settlement_point].push({ x: new Date(p.interval_ending), y: p.price });
      }
      pushChartPoints(msg.new_points);
      updateStats(msg.stats);
      renderSPTable();
      document.getElementById('last-update').textContent = fmtTsShort(new Date().toISOString());
      break;
    }

    case 'alert_triggered': {
      const ev = msg.event;
      prependEvent(ev);
      const verb = ev.condition === 'above' ? 'above' : 'below';
      toast(
        `ALERT: ${ev.alert_name}`,
        `${ev.settlement_point} ${fmtPrice(ev.price)} (${verb} ${fmtPrice(ev.threshold)})`,
        'alert',
        8000,
      );
      playAlertBeep();
      break;
    }

    case 'heartbeat':
    case 'pong':
      break;
  }
}

// ── Alert beep (Web Audio API) ────────────────────────────────────────────────

function playAlertBeep() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.type = 'sine';
    osc.frequency.setValueAtTime(880, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(440, ctx.currentTime + 0.3);
    gain.gain.setValueAtTime(0.25, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.4);
    osc.start(ctx.currentTime);
    osc.stop(ctx.currentTime + 0.4);
  } catch (_) { /* audio not available */ }
}

// ── Toast notifications ───────────────────────────────────────────────────────

function toast(title, body, type = 'info', duration = 5000) {
  const container = document.getElementById('toasts');
  const div = document.createElement('div');
  div.className = `toast toast-${type}`;
  div.innerHTML = `
    <div>
      <div class="toast-title">${esc(title)}</div>
      ${body ? `<div class="toast-body">${esc(body)}</div>` : ''}
    </div>
    <button class="toast-close" onclick="this.closest('.toast').remove()">×</button>
  `;
  container.appendChild(div);
  requestAnimationFrame(() => requestAnimationFrame(() => div.classList.add('show')));
  setTimeout(() => {
    div.classList.remove('show');
    setTimeout(() => div.remove(), 300);
  }, duration);
}

// ── Misc ──────────────────────────────────────────────────────────────────────

function clearLogView() {
  alertEventsLocal = [];
  renderEventLog(alertEventsLocal);
}

function esc(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// ── Boot ──────────────────────────────────────────────────────────────────────

populateSPDropdown();
initChart();
connect();
