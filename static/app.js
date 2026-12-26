'use strict';
/* Smoke Test Dashboard - single page app (no dependencies).
   All dynamic text goes through html`` which escapes interpolations (XSS-safe). */

// ------------------------------------------------------------------ helpers
class Raw { constructor(s) { this.s = s; } }
const raw = (s) => new Raw(String(s));
const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ESC[c]);
const val = (v) => (v instanceof Raw ? v.s : Array.isArray(v) ? v.map(val).join('') : v === null || v === undefined || v === false ? '' : esc(v));
const html = (strings, ...vals) => new Raw(strings.reduce((o, s, i) => o + s + (i < vals.length ? val(vals[i]) : ''), ''));
const $ = (s, r = document) => r.querySelector(s);

const STATUS_COLOR = { PASS: 'var(--passed)', FAIL: 'var(--fail)', TODO: 'var(--todo)', EXECUTING: 'var(--exec)', ABORTED: 'var(--abort)', OTHER: 'var(--other)' };
const STATUS_LABEL = { PASS: 'Pass', FAIL: 'Fail', TODO: 'To do', EXECUTING: 'Executing', ABORTED: 'Aborted', OTHER: 'Other' };
const STATUS_ORDER = ['PASS', 'FAIL', 'ABORTED', 'EXECUTING', 'TODO', 'OTHER'];
const LEVEL_LABEL = { critical: 'Critical', high: 'High', medium: 'Medium', low: 'Low', ok: 'OK' };
const PLAT = { android: ['Android', 'var(--android)'], ios: ['iOS', 'var(--ios)'] };
const platLabel = (p) => (PLAT[p] ? PLAT[p][0] : p ? p[0].toUpperCase() + p.slice(1) : '?');
const platColor = (p) => (PLAT[p] ? PLAT[p][1] : '#64748b');

const fmtDate = (iso, time = true) => {
  if (!iso) return '–';
  const d = new Date(iso);
  if (isNaN(d)) return '–';
  return d.toLocaleString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', ...(time ? { hour: '2-digit', minute: '2-digit' } : {}) });
};
const fmtPct = (v) => (v === null || v === undefined ? '–' : `${Number.isInteger(v) ? v : v.toFixed(1)}%`);
const isGood = (s) => s === 'PASS';

const badge = (s) => html`<span class="badge b-${s}">${STATUS_LABEL[s] || s}</span>`;
const levelBadge = (l) => html`<span class="badge b-${l}">${LEVEL_LABEL[l] || l}</span>`;
const platTag = (p) => html`<span class="plat"><i style="background:${platColor(p)}"></i>${platLabel(p)}</span>`;
const statusDots = (t, plats) => html`<span class="sdots">${plats.map((p) => {
  const st = t.current[p];
  return html`<span class="sdot s-${st || 'OTHER'}" title="${platLabel(p)}: ${st ? STATUS_LABEL[st] || st : 'not in latest execution'}">${platLabel(p)[0]}</span>`;
})}</span>`;
const defectTags = (list) => html`${(list || []).map((d) => html`<span class="defect">${d}</span> `)}`;

function statusBar(counts, big = false) {
  const total = STATUS_ORDER.reduce((a, s) => a + (counts[s] || 0), 0);
  if (!total) return html`<div class="bar ${big ? 'lg' : ''}"></div>`;
  return html`<div class="bar ${big ? 'lg' : ''}">${STATUS_ORDER.filter((s) => counts[s]).map((s) =>
    html`<span class="s-${s}" style="width:${(100 * counts[s] / total).toFixed(2)}%" title="${STATUS_LABEL[s]}: ${counts[s]}"></span>`)}</div>`;
}

function donut(counts) {
  const total = counts.total || 0, r = 34, c = 2 * Math.PI * r;
  let off = 0;
  const segs = total ? STATUS_ORDER.filter((s) => counts[s] > 0).map((s) => {
    const len = (counts[s] / total) * c;
    const el = html`<circle cx="50" cy="50" r="${r}" fill="none" stroke-width="12" style="stroke:${raw(STATUS_COLOR[s])}" stroke-dasharray="${len.toFixed(2)} ${(c - len).toFixed(2)}" stroke-dashoffset="${(-off).toFixed(2)}"><title>${STATUS_LABEL[s]}: ${counts[s]}</title></circle>`;
    off += len;
    return el;
  }) : [];
  const pct = total ? Math.round((100 * counts.PASS) / total) : null;
  return html`<svg class="donut" width="92" height="92" viewBox="0 0 100 100" role="img" aria-label="Pass rate ${pct === null ? 'n/a' : pct + '%'}">
    <circle cx="50" cy="50" r="${r}" fill="none" stroke-width="12" style="stroke:var(--todo-soft)"/>
    <g transform="rotate(-90 50 50)">${segs}</g>
    <text x="50" y="55" text-anchor="middle" font-size="20" font-weight="700">${pct === null ? '–' : pct + '%'}</text></svg>`;
}

// ------------------------------------------------------------------ state
const S = {
  data: null, meta: null, tab: 'overview', online: true, lastOk: null, metric: 'passRate',
  sort: { col: 'score', dir: -1 }, openAreas: new Set(), drawer: null, tok: 0, error: null,
  f: { tests: { q: '', area: '', level: '', status: '' }, retest: { q: '', area: '', level: '', all: false } },
};
const TABS = [['overview', 'Overview'], ['release', 'Release coverage'], ['retest', 'Retest'], ['areas', 'Areas'], ['trend', 'Trends'], ['tests', 'All tests'], ['files', 'Reports'], ['settings', 'Settings']];
const NO_DATA_TABS = ['release', 'settings'];   // usable before the first smoke report exists

async function api(path) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 8000);
  try {
    const r = await fetch(path, { cache: 'no-store', signal: ctl.signal });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } finally { clearTimeout(timer); }
}

// ------------------------------------------------------------------ live updates
async function poll() {
  try {
    const m = await api('/api/meta');
    S.online = true; S.lastOk = new Date();
    if (!S.meta || m.instance !== S.meta.instance || m.version !== S.meta.version) await loadState();
    else { S.meta = m; paintLive(false); }
  } catch (e) {
    S.online = false; paintLive(false);
  }
}

async function loadState() {
  const d = await api('/api/state');
  const prev = S.data;
  S.data = d; S.meta = d.meta; S.error = null;
  if (prev) announce(prev, d);
  render();
  paintLive(!!prev);
  if (S.drawer) refreshDrawer();
  if (typeof relOnState === 'function') relOnState();
}

function announce(prev, next) {
  const was = new Map(prev.executions.map((e) => [e.id, e]));
  const now = new Map(next.executions.map((e) => [e.id, e]));
  for (const [id, e] of now) {
    const o = was.get(id);
    if (!o) toast('New report loaded', `${platLabel(e.platform)} · ${e.release} · ${fmtPct(e.passRate)} passed`);
    else if (o.modified !== e.modified || o.size !== e.size) toast('Report updated', e.file);
  }
  for (const [id, e] of was) if (!now.has(id)) toast('Report removed', e.file);
  const oldRel = new Set((prev.releases || []).map((r) => r.id));
  for (const r of next.releases || []) if (!oldRel.has(r.id)) toast('New release notes loaded', `${r.name} · ${r.items} items · ${fmtPct(r.coverage)} covered`);
}

function toast(title, text) {
  const box = $('#toasts');
  const el = document.createElement('div');
  el.className = 'toast';
  el.innerHTML = html`<b>${title}</b>${text}`.s;
  box.appendChild(el);
  setTimeout(() => el.remove(), 7000);
}

function paintLive(pulse) {
  const el = $('#live');
  if (!el) return;
  const m = S.meta;
  let cls = 'live', txt;
  if (!S.online) { cls += ' off'; txt = 'Server offline – showing last data'; }
  else if (m && !m.folderOk) { cls += ' warn'; txt = 'Report folder not accessible'; }
  else if (m && Object.values(m.sources || {}).some((s) => s.folder && !s.ok)) { cls += ' warn'; txt = 'A watched folder is not accessible'; }
  else { txt = `Live · checked ${S.lastOk ? S.lastOk.toLocaleTimeString('en-GB') : '…'}`; }
  if (pulse) cls += ' pulse';
  el.className = cls;
  el.innerHTML = `<span class="dot"></span>${esc(txt)}`;
  el.title = m ? `Watching ${m.folder}\n${m.files} report(s) loaded` : '';
  if (m && m.sources && m.sources.release) el.title += `\nRelease notes: ${m.sources.release.files} · Test case files: ${(m.sources.testcase || {}).files || 0}`;
}

// ------------------------------------------------------------------ rendering
function render() {
  const app = $('#app');
  const ae = document.activeElement;
  const keep = ae && ae.id ? { id: ae.id, s: ae.selectionStart, e: ae.selectionEnd } : null;
  const y = window.scrollY;
  try {
    app.innerHTML = (S.data ? shell() : html`<div class="spinner"></div>`).s;
  } catch (err) {
    console.error(err);
    app.innerHTML = html`<main><div class="banner err"><div><b>The view could not be displayed.</b><br>${String(err.message || err)}<br><button class="btn" data-act="reload">Reload</button></div></div></main>`.s;
  }
  fillResults();
  window.scrollTo(0, y);
  paintLive(false);
  if (keep) {
    const el = document.getElementById(keep.id);
    if (el) { el.focus(); try { el.setSelectionRange(keep.s, keep.e); } catch (_) { /* not a text input */ } }
  }
}

function shell() {
  const d = S.data, retest = d.summary.retestCount;
  return html`
  <header class="topbar"><div class="topbar-in">
    <div class="brand"><img class="brand-logo" src="/knappschaft-logo.svg" alt="Knappschaft – für meine Gesundheit!" width="160" height="36">
      <div class="brand-title"><h1>Smoke Test Dashboard</h1><small>${d.executions[0] ? 'ePA · ' + d.executions[d.executions.length - 1].release : 'waiting for reports'}</small></div></div>
    <nav class="tabs">${TABS.map(([id, label]) => html`<button class="tab ${S.tab === id ? 'active' : ''}" data-act="tab" data-tab="${id}">${label}${id === 'retest' && retest ? html`<span class="count">${retest}</span>` : ''}</button>`)}</nav>
    <div class="tools"><div id="live" class="live"></div></div>
  </div></header>
  <main>${banners()}${d.executions.length || NO_DATA_TABS.includes(S.tab) ? view() : emptyState()}</main>`;
}

function banners() {
  const m = S.meta, out = [];
  if (!m.folderOk) out.push(html`<div class="banner err"><div><b>Report folder is not accessible.</b> Showing the last known data. Folder: <span class="mono">${m.folder}</span></div></div>`);
  for (const e of m.errors) out.push(html`<div class="banner warn"><div><b>${e.file}</b> could not be read (${e.message}). It will be retried automatically.</div></div>`);
  if (m.pending.length) out.push(html`<div class="banner info"><div>Waiting for file copy to finish: ${m.pending.join(', ')}</div></div>`);
  for (const [k, label] of [['release', 'Release notes'], ['testcase', 'Test case']]) {
    const s = (m.sources || {})[k];
    if (!s) continue;
    if (s.folder && !s.ok) out.push(html`<div class="banner warn"><div><b>${label} folder is not accessible.</b> <span class="mono">${s.folder}</span> – <a href="#/settings">check the settings</a></div></div>`);
    for (const e of s.errors) out.push(html`<div class="banner warn"><div><b>${e.file}</b> could not be read (${e.message}). It will be retried automatically.</div></div>`);
  }
  return out;
}

function emptyState() {
  return html`<div class="card empty"><b>No reports found yet</b>Drop Xray / Jira “Test Execution” Word reports (.docx) into<br><span class="mono">${S.meta.folder}</span><br>– they are picked up automatically within a few seconds.</div>`;
}

function view() {
  switch (S.tab) {
    case 'release': return relView();
    case 'settings': return settingsView();
    case 'retest': return retestView();
    case 'areas': return areasView();
    case 'trend': return trendView();
    case 'tests': return testsView();
    case 'files': return filesView();
    default: return overviewView();
  }
}

const head = (title, sub, right = '') => html`<div class="page-head"><div class="grow"><h2>${title}</h2><p>${sub}</p></div>${right}</div>`;
const curExecs = () => S.data.summary.platforms.map((p) => S.data.executions.find((e) => e.id === S.data.summary.currentExecutions[p])).filter(Boolean);
const tById = (k) => S.data.tests.find((t) => t.key === k);

// ------------------------------------------------------------------ overview
function overviewView() {
  const d = S.data, sm = d.summary, plats = sm.platforms;
  const needs = d.tests.filter((t) => t.needsRetest);
  const execs = curExecs();
  const latest = d.executions.reduce((a, e) => ((e.ts || '') > (a.ts || '') ? e : a), d.executions[0]);
  return html`
  ${head('Overview', `Latest result per platform for ${latest.release}. Everything updates automatically when reports change.`)}
  <div class="grid g-kpi" style="margin-bottom:16px">
    ${execs.map((e) => html`<div class="card kpi">${donut(e.counts)}
      <div class="grow"><div class="label">${platLabel(e.platform)} · tests passed</div>
        <div class="value">${e.counts.PASS}<small> / ${e.counts.total}</small></div>
        <div class="meta">${e.counts.FAIL ? html`<b style="color:var(--fail)">${e.counts.FAIL} failed</b> · ` : ''}${e.counts.TODO + e.counts.EXECUTING + e.counts.ABORTED ? `${e.counts.TODO + e.counts.EXECUTING + e.counts.ABORTED} not completed · ` : ''}steps ${fmtPct(e.stepPassRate)}</div>
        <div class="meta">${e.build || e.file}</div></div></div>`)}
    <div class="card kpi click" data-act="tab" data-tab="retest" tabindex="0">
      <div class="grow"><div class="label">Tests to retest</div>
        <div class="value" style="color:${needs.length ? 'var(--critical)' : 'var(--passed)'}">${needs.length}<small> of ${sm.testCount}</small></div>
        <div class="meta">${sm.criticalCount} critical · ${needs.filter((t) => t.level === 'high').length} high · ${needs.filter((t) => t.level === 'medium').length} medium</div></div></div>
    <div class="card kpi"><div class="grow"><div class="label">Linked defects</div>
      <div class="value">${sm.openDefects.length}</div>
      <div class="meta chips">${sm.openDefects.length ? defectTags(sm.openDefects) : 'No defects linked'}</div></div></div>
  </div>

  <div class="grid g-2" style="margin-bottom:16px">
    <div class="card"><div class="card-head"><h2>Retest first</h2><span class="sub">highest risk across platforms</span><span class="grow"></span>
      <button class="btn" data-act="tab" data-tab="retest">Full retest plan →</button></div>
      ${needs.length ? needs.slice(0, 5).map((t) => focusItem(t, 3)) : html`<div class="empty"><b>Nothing to retest</b>All tests passed on every platform with no findings.</div>`}
    </div>
    <div class="stack-v">
      <div class="card"><div class="card-head"><h2>Areas by risk</h2><span class="grow"></span><button class="btn" data-act="tab" data-tab="areas">All areas →</button></div>
        ${areaRiskList()}</div>
      <div class="card"><div class="card-head"><h2>Changes &amp; differences</h2></div>${changesBlock()}</div>
    </div>
  </div>

  <div class="grid g-2" style="margin-bottom:16px">
    <div class="card"><div class="card-head"><h2>Trend</h2><span class="grow"></span>${metricSeg()}</div>${trendChartBlock()}</div>
    <div class="card"><div class="card-head"><h2>Area × execution</h2><span class="sub">pass rate per area</span></div>${heatmap()}</div>
  </div>`;
}

function focusItem(t, maxReasons) {
  const plats = S.data.summary.platforms;
  const rs = [...t.reasons].sort((a, b) => b.points - a.points);
  const uniq = [];
  const seen = new Set();
  for (const r of rs) { const k = r.text; if (!seen.has(k)) { seen.add(k); uniq.push(r); } }
  return html`<div class="focus-item" data-act="open" data-key="${t.key}" tabindex="0" role="button">
    <div class="score ${t.level}"><div>${t.score}<small>SCORE</small></div></div>
    <div class="grow"><div class="ttl">${t.summary}</div>
      <div class="row small muted" style="gap:8px;margin-top:2px"><span class="key">${t.key}</span><span class="tag">${t.area}</span>${statusDots(t, plats)}${defectTags(t.defects)}</div>
      <ul class="reasons">${uniq.slice(0, maxReasons).map((r) => html`<li><span class="pts">+${r.points}</span><span>${r.text}${r.platform ? html` <span class="muted">(${platLabel(r.platform)})</span>` : ''}</span></li>`)}
        ${uniq.length > maxReasons ? html`<li class="muted"><span class="pts"></span>+ ${uniq.length - maxReasons} more finding(s)</li>` : ''}</ul></div>
    <div>${levelBadge(t.level)}</div></div>`;
}

function areaRiskList() {
  const areas = S.data.areas, max = Math.max(1, ...areas.map((a) => a.risk));
  const risky = areas.filter((a) => a.risk > 0);
  const clean = areas.length - risky.length;
  if (!risky.length) return html`<div class="empty"><b>All areas are clean</b>${areas.length} areas, no findings.</div>`;
  return html`${risky.slice(0, 6).map((a) => html`<div class="pbar" style="grid-template-columns:minmax(120px,1.2fr) 2fr 70px;margin-bottom:9px;cursor:pointer" data-act="goto-area" data-name="${a.name}">
      <span class="ttl" style="font-weight:600">${a.name}</span>
      <div class="bar"><span style="width:${(100 * a.risk / max).toFixed(1)}%;background:var(--${a.maxScore >= 50 ? 'critical' : a.maxScore >= 30 ? 'high' : 'medium'})"></span></div>
      <span class="pct">${a.retest.length} / ${a.tests.length}</span></div>`)}
    ${clean ? html`<div class="small muted" style="margin-top:6px">${clean} further area(s) without findings</div>` : ''}`;
}

function changesBlock() {
  const d = S.data, items = [];
  for (const e of d.executions) {
    if (!e.current || !e.changes) continue;
    const c = e.changes, parts = [];
    if (c.newFails.length) parts.push(html`<b style="color:var(--fail)">${c.newFails.length} new failure(s)</b>: ${keyLinks(c.newFails)}`);
    if (c.fixed.length) parts.push(html`<b style="color:var(--passed)">${c.fixed.length} fixed</b>: ${keyLinks(c.fixed)}`);
    if (c.stillFailing.length) parts.push(html`${c.stillFailing.length} still not passing: ${keyLinks(c.stillFailing)}`);
    if (c.newTests.length) parts.push(html`${c.newTests.length} new test(s)`);
    if (c.removedTests.length) parts.push(html`${c.removedTests.length} removed test(s)`);
    items.push(html`<div style="margin-bottom:8px">${platTag(e.platform)} <span class="muted small">vs. previous report (${fmtDate(d.executions.find((x) => x.id === c.previous)?.ts, false)})</span><br>${parts.length ? parts.map((p) => html`<div class="small">${p}</div>`) : html`<div class="small muted">No changes</div>`}</div>`);
  }
  const diverge = d.tests.filter((t) => new Set(Object.values(t.current).filter(Boolean)).size > 1);
  if (diverge.length) items.push(html`<div><b class="small">Platforms disagree</b>${diverge.map((t) => html`<div class="small" data-act="open" data-key="${t.key}" style="cursor:pointer;margin-top:3px" tabindex="0"><span class="key">${t.key}</span> ${t.summary} ${statusDots(t, d.summary.platforms)}</div>`)}</div>`);
  if (!items.length) return html`<div class="muted small">With the next report for a platform, new failures and fixes appear here. Currently no differences between platforms.</div>`;
  return items;
}
const keyLinks = (keys) => html`${keys.map((k) => html`<a href="#" class="key" data-act="open" data-key="${k}">${k}</a> `)}`;

// ------------------------------------------------------------------ trend model & charts
function trendModel() {
  const ex = [...S.data.executions].sort((a, b) => (a.ts || '').localeCompare(b.ts || ''));
  const cats = [];
  for (const e of ex) if (!cats.find((c) => c.name === e.release)) cats.push({ name: e.release, ts: e.ts });
  const plats = S.data.summary.platforms;
  const series = plats.map((p) => ({ plat: p, pts: cats.map((c) => ex.filter((e) => e.platform === p && e.release === c.name).pop() || null) }));
  return { cats, series };
}
const METRICS = {
  passRate: ['Tests passed %', (e) => e.passRate, true],
  stepPassRate: ['Steps passed %', (e) => e.stepPassRate, true],
  open: ['Tests not passing', (e) => e.counts.total - e.counts.PASS, false],
};
const metricSeg = () => html`<div class="seg">${Object.entries(METRICS).map(([k, m]) => html`<button class="${S.metric === k ? 'active' : ''}" data-act="metric" data-m="${k}">${m[0]}</button>`)}</div>`;

function trendChartBlock() {
  const { cats, series } = trendModel();
  const [label, fn, isPct] = METRICS[S.metric];
  const W = 640, H = 250, L = 42, R = 24, T = 26, B = 52;
  const vals = series.flatMap((s) => s.pts.filter(Boolean).map(fn)).filter((v) => v !== null && v !== undefined);
  let lo = 0, hi = 100;
  if (isPct) { const mn = Math.min(...vals, 100); lo = Math.max(0, Math.floor((mn - 8) / 10) * 10); if (hi - lo < 20) lo = hi - 20; }
  else { hi = Math.max(4, Math.ceil(Math.max(0, ...vals) * 1.3)); }
  const x = (i) => (cats.length === 1 ? (L + W - R) / 2 : L + 30 + ((W - R - L - 60) * i) / (cats.length - 1));
  const y = (v) => T + (H - T - B) * (1 - (v - lo) / (hi - lo || 1));
  const ticks = 4, grid = [];
  for (let i = 0; i <= ticks; i++) {
    const v = lo + ((hi - lo) * i) / ticks, yy = y(v);
    grid.push(html`<line class="grid-l" x1="${L}" x2="${W - R}" y1="${yy}" y2="${yy}"/><text x="${L - 8}" y="${yy + 4}" text-anchor="end">${isPct ? Math.round(v) + '%' : Math.round(v)}</text>`);
  }
  const lines = series.map((s) => {
    const pts = s.pts.map((e, i) => (e && fn(e) !== null ? [x(i), y(fn(e)), e, fn(e)] : null)).filter(Boolean);
    return html`${pts.length > 1 ? html`<polyline fill="none" stroke-width="2.5" style="stroke:${raw(platColor(s.plat))}" points="${pts.map((p) => p[0] + ',' + p[1]).join(' ')}"/>` : ''}
      ${pts.map((p, k) => html`<circle cx="${p[0]}" cy="${p[1]}" r="6" style="fill:${raw(platColor(s.plat))}"><title>${platLabel(s.plat)} · ${p[2].release} · ${p[2].build}\n${label}: ${isPct ? fmtPct(p[3]) : p[3]}</title></circle>
        <text x="${p[0] + (s.plat === series[0].plat ? -10 : 10)}" y="${p[1] - 11}" text-anchor="${s.plat === series[0].plat ? 'end' : 'start'}" style="fill:var(--text);font-weight:650">${isPct ? fmtPct(p[3]) : p[3]}</text>`)}`;
  });
  const xl = cats.map((c, i) => html`<text x="${x(i)}" y="${H - B + 20}" text-anchor="middle" style="fill:var(--text);font-weight:600">${c.name.length > 22 ? c.name.slice(0, 21) + '…' : c.name}</text><text x="${x(i)}" y="${H - B + 35}" text-anchor="middle">${fmtDate(c.ts, false)}</text>`);
  return html`<div class="legend" style="margin-bottom:6px">${series.map((s) => html`<span><i class="pdot" style="background:${platColor(s.plat)}"></i>${platLabel(s.plat)}</span>`)}<span class="grow"></span><span>${label}</span></div>
    <svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Trend of ${label}">${grid}${lines}${xl}</svg>
    ${cats.length < 2 ? html`<div class="small muted">Only one release so far – the line grows with every new report (e.g. a later beta or release candidate).</div>` : ''}`;
}

function heatmap() {
  const d = S.data, ex = [...d.executions].sort((a, b) => (a.ts || '').localeCompare(b.ts || ''));
  const cols = `minmax(120px,1.6fr) repeat(${ex.length}, minmax(54px,1fr))`;
  const cls = (v) => (v === null ? 'h-none' : v >= 100 ? 'h-ok' : v >= 80 ? 'h-mid' : 'h-bad');
  return html`<div class="heat" style="grid-template-columns:${cols}">
    <div></div>${ex.map((e) => html`<div class="hd" title="${e.file}">${platLabel(e.platform)}<br>${fmtDate(e.ts, false).replace(/ \d{4}$/, '')}</div>`)}
    ${d.areas.map((a) => html`<div class="rl" title="${a.name}" data-act="goto-area" data-name="${a.name}">${a.name}</div>
      ${ex.map((e) => { const t = a.trend.find((x) => x.execId === e.id); const v = t ? t.passRate : null;
        return html`<div class="cell ${cls(v)}" title="${a.name} · ${platLabel(e.platform)}: ${t ? t.pass + ' of ' + t.total + ' passed' : 'no tests'}">${v === null ? '–' : Math.round(v) + '%'}</div>`; })}`)}
  </div>`;
}

// ------------------------------------------------------------------ retest view
function filterTests(list, f) {
  const q = (f.q || '').trim().toLowerCase();
  return list.filter((t) => (!f.area || t.area === f.area) && (!f.level || t.level === f.level)
    && (!q || `${t.key} ${t.summary} ${t.area} ${t.defects.join(' ')}`.toLowerCase().includes(q))
    && statusMatch(t, f.status));
}
function statusMatch(t, s) {
  const vals = Object.values(t.current).filter(Boolean);
  switch (s) {
    case 'issues': return vals.some((v) => v !== 'PASS');
    case 'FAIL': return vals.includes('FAIL');
    case 'open': return vals.some((v) => ['TODO', 'EXECUTING', 'ABORTED'].includes(v));
    case 'diverge': return new Set(vals).size > 1;
    case 'PASS': return vals.length > 0 && vals.every((v) => v === 'PASS');
    default: return true;
  }
}
const areaSelect = (scope, cur) => html`<select class="input" data-f="area" data-scope="${scope}" id="${scope}-area"><option value="">All areas</option>${S.data.areas.map((a) => html`<option value="${a.name}" ${a.name === cur ? raw('selected') : ''}>${a.name}</option>`)}</select>`;
const levelSelect = (scope, cur) => html`<select class="input" data-f="level" data-scope="${scope}" id="${scope}-level"><option value="">All levels</option>${['critical', 'high', 'medium', 'low', 'ok'].map((l) => html`<option value="${l}" ${l === cur ? raw('selected') : ''}>${LEVEL_LABEL[l]}</option>`)}</select>`;

function retestList() {
  const f = S.f.retest;
  const base = S.data.tests.filter((t) => (f.all ? t.score > 0 : t.needsRetest));
  return filterTests(base, f);
}
function retestView() {
  const f = S.f.retest;
  return html`
  ${head('Retest plan', 'Tests ranked by risk. The score adds up findings such as failures, regressions, linked defects, steps that were never executed, and platform differences.',
    html`<button class="btn" data-act="copy">Copy list</button><button class="btn primary" data-act="csv">Export CSV</button>`)}
  <div class="card flush">
    <div class="toolbar">
      <input id="retest-q" class="input search" type="search" placeholder="Search key, title, defect …" value="${f.q}" data-f="q" data-scope="retest" autocomplete="off">
      ${areaSelect('retest', f.area)}${levelSelect('retest', f.level)}
      <label class="chk"><input type="checkbox" data-f="all" data-scope="retest" ${f.all ? raw('checked') : ''}> include minor findings</label>
      <span class="grow"></span><span id="retest-count" class="muted small"></span></div>
    <div id="results" style="padding:6px 18px 16px"></div>
  </div>
  <div class="card" style="margin-top:16px"><div class="card-head"><h2>How the score works</h2></div>
    <div class="small muted" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:6px 24px">
      <div><b>+50</b> failed in the latest execution</div><div><b>+20</b> regression (passed in the previous report)</div>
      <div><b>+15</b> recurring failure / PASS with unexecuted steps</div><div><b>+25</b> PASS although a step failed, or test missing in latest execution</div>
      <div><b>+10–20</b> linked defect(s), result without failed step, platforms disagree, unstable history</div><div><b>≥ 50</b> critical · <b>≥ 30</b> high · <b>≥ 15</b> medium (retest) · below: minor</div></div></div>`;
}
function retestResults() {
  const list = retestList();
  const cnt = $('#retest-count'); if (cnt) cnt.textContent = `${list.length} test(s)`;
  if (!list.length) return html`<div class="empty"><b>No tests match</b>${S.f.retest.all ? 'Adjust the filters.' : 'Nothing needs a retest with the current filters.'}</div>`;
  return list.map((t) => focusItem(t, 6));
}

// ------------------------------------------------------------------ areas view
function areaDelta(a, plat) {
  const tr = a.trend.filter((x) => x.platform === plat);
  if (tr.length < 2) return '';
  const dlt = tr[tr.length - 1].passRate - tr[tr.length - 2].passRate;
  if (!dlt) return html`<span class="muted" title="unchanged vs. previous report">＝</span>`;
  return html`<span style="color:var(${dlt > 0 ? '--passed' : '--fail'})" title="vs. previous report">${dlt > 0 ? '▲' : '▼'} ${Math.abs(dlt).toFixed(0)}</span>`;
}
function areasView() {
  const d = S.data, plats = d.summary.platforms;
  return html`${head('Areas', 'Functional areas ranked by retest risk. Areas are derived from test titles – adjust the keywords in areas.json.')}
  <div class="grid g-areas">${d.areas.map((a) => {
    const open = S.openAreas.has(a.name);
    const list = (open ? a.tests : a.tests.filter((k) => tById(k).score > 0)).map(tById).sort((x, y) => y.score - x.score || x.key.localeCompare(y.key));
    const level = a.maxScore >= 50 ? 'critical' : a.maxScore >= 30 ? 'high' : a.maxScore >= 15 ? 'medium' : a.risk > 0 ? 'low' : 'ok';
    const defs = [...new Set(a.tests.flatMap((k) => tById(k).defects))];
    return html`<div class="card area-card ${level === 'critical' ? 'hot' : ''}" id="area-${encodeURIComponent(a.name)}">
      <div class="row"><h2 class="grow">${a.name}</h2>${a.retest.length ? html`<span class="muted small">${a.retest.length} to retest</span>` : ''}${levelBadge(level)}</div>
      ${plats.map((p) => { const c = a.current[p]; return html`<div class="pbar"><span>${platTag(p)}</span>${statusBar({ PASS: c.pass, FAIL: c.fail, TODO: c.other, total: c.total })}<span class="pct">${fmtPct(c.passRate)} ${areaDelta(a, p)}</span></div>`; })}
      ${defs.length ? html`<div class="chips">${defectTags(defs)}</div>` : ''}
      <div class="area-tests">${list.length ? list.map((t) => html`<div class="area-test" data-act="open" data-key="${t.key}" tabindex="0" role="button"><span class="key">${t.key}</span><span class="sum" title="${t.summary}">${t.summary}</span>${statusDots(t, plats)}</div>`)
        : html`<div class="area-test" style="cursor:default"><span></span><span class="muted small">No findings in this area</span><span></span></div>`}
        <div class="area-test" style="grid-template-columns:1fr;cursor:pointer" data-act="toggle-area" data-name="${a.name}" tabindex="0"><span class="muted small" style="text-align:center">${open ? 'Show findings only' : `Show all ${a.tests.length} tests`}</span></div></div>
    </div>`; })}</div>`;
}

// ------------------------------------------------------------------ trend view
function trendView() {
  const d = S.data, ex = [...d.executions].sort((a, b) => (a.ts || '').localeCompare(b.ts || ''));
  return html`${head('Trends', 'Release over release, per platform. Add new reports to the folder to extend the trend.')}
  <div class="grid g-2" style="margin-bottom:16px">
    <div class="card"><div class="card-head"><h2>Trend by release</h2><span class="grow"></span>${metricSeg()}</div>${trendChartBlock()}</div>
    <div class="card"><div class="card-head"><h2>Execution results</h2></div>
      ${ex.map((e) => html`<div style="margin-bottom:14px"><div class="row small" style="margin-bottom:4px">${platTag(e.platform)}<span class="muted grow">${e.release} · ${e.build || ''}</span><b>${fmtPct(e.passRate)}</b></div>${statusBar(e.counts, true)}
        <div class="legend" style="margin-top:4px">${STATUS_ORDER.filter((s) => e.counts[s]).map((s) => html`<span><i class="pdot" style="background:${raw(STATUS_COLOR[s])}"></i>${STATUS_LABEL[s]} ${e.counts[s]}</span>`)}</div></div>`)}</div>
  </div>
  <div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Areas to retest over time</h2><span class="sub">pass rate per area and report – red cells need attention</span></div>${heatmap()}</div>
  <div class="card flush"><div class="card-head" style="padding:16px 18px 0"><h2>Recurring &amp; unstable tests</h2></div>${unstableTable()}</div>`;
}
function unstableTable() {
  const rows = S.data.tests.filter((t) => t.history.some((h) => h.status !== 'PASS')).slice(0, 15);
  if (!rows.length) return html`<div class="empty"><b>No failing history</b>Every test has passed in every report so far.</div>`;
  return html`<div class="table-wrap"><table><thead><tr><th>Test</th><th>Area</th><th>History (oldest → newest)</th><th>Score</th></tr></thead><tbody>
    ${rows.map((t) => html`<tr class="click" data-act="open" data-key="${t.key}" tabindex="0"><td><span class="key">${t.key}</span><div class="sum">${t.summary}</div></td><td><span class="tag">${t.area}</span></td>
      <td><span class="row" style="gap:4px">${t.history.map((h) => html`<span class="sdot s-${h.status}" title="${platLabel(h.platform)} · ${fmtDate(h.ts, false)}: ${h.status}">${platLabel(h.platform)[0]}</span>`)}</span></td>
      <td>${levelBadge(t.level)} <b>${t.score}</b></td></tr>`)}</tbody></table></div>`;
}

// ------------------------------------------------------------------ all tests view
function sortedTests() {
  const plats = S.data.summary.platforms, { col, dir } = S.sort;
  const keyOf = (t) => (col === 'score' ? t.score : col === 'key' ? t.key : col === 'summary' ? t.summary.toLowerCase() : col === 'area' ? t.area : col.startsWith('p:') ? STATUS_ORDER.indexOf(t.current[col.slice(2)] || 'OTHER') : t.score);
  void plats;
  return filterTests(S.data.tests, S.f.tests).sort((a, b) => {
    const x = keyOf(a), y = keyOf(b);
    return (x < y ? -1 : x > y ? 1 : a.key.localeCompare(b.key)) * dir;
  });
}
function testsView() {
  const f = S.f.tests;
  return html`${head('All tests', 'Every test of the latest executions. Click a row for steps, defects, requirements and history.')}
  <div class="card flush"><div class="toolbar">
    <input id="tests-q" class="input search" type="search" placeholder="Search key, title, defect …" value="${f.q}" data-f="q" data-scope="tests" autocomplete="off">
    ${areaSelect('tests', f.area)}${levelSelect('tests', f.level)}
    <select class="input" id="tests-status" data-f="status" data-scope="tests">${[['', 'Any status'], ['issues', 'Not passing'], ['FAIL', 'Failed'], ['open', 'Not executed'], ['diverge', 'Platforms disagree'], ['PASS', 'Passed everywhere']].map(([v, l]) => html`<option value="${v}" ${v === f.status ? raw('selected') : ''}>${l}</option>`)}</select>
    <span class="grow"></span><span id="tests-count" class="muted small"></span></div>
    <div class="table-wrap" id="results"></div></div>`;
}
function testsResults() {
  const plats = S.data.summary.platforms, list = sortedTests();
  const cnt = $('#tests-count'); if (cnt) cnt.textContent = `${list.length} of ${S.data.tests.length} tests`;
  const th = (col, label, cls = '') => html`<th class="sort ${cls}" data-act="sort" data-col="${col}">${label}${S.sort.col === col ? (S.sort.dir > 0 ? ' ▴' : ' ▾') : ''}</th>`;
  if (!list.length) return html`<div class="empty"><b>No tests match</b>Adjust the filters.</div>`;
  return html`<table><thead><tr>${th('score', 'Risk')}${th('key', 'Key')}${th('summary', 'Title')}${th('area', 'Area')}${plats.map((p) => th('p:' + p, platLabel(p)))}<th>Defects</th></tr></thead><tbody>
    ${list.map((t) => html`<tr class="click" data-act="open" data-key="${t.key}" tabindex="0"><td class="nowrap">${levelBadge(t.level)} ${t.score ? html`<b>${t.score}</b>` : ''}</td><td class="key">${t.key}</td>
      <td><div class="sum">${t.summary}</div></td><td><span class="tag">${t.area}</span></td>
      ${plats.map((p) => html`<td>${t.current[p] ? badge(t.current[p]) : html`<span class="badge b-none">not run</span>`}</td>`)}<td>${defectTags(t.defects)}</td></tr>`)}</tbody></table>`;
}

// ------------------------------------------------------------------ reports view
function filesView() {
  const d = S.data, m = S.meta;
  const ex = [...d.executions].sort((a, b) => (b.ts || '').localeCompare(a.ts || ''));
  return html`${head('Reports', 'Word reports found in the watched folder. Drop new files in – they are analysed automatically.')}
  <div class="card" style="margin-bottom:16px"><div class="row"><div class="grow"><div class="small muted">Watched folder</div><div class="mono" style="word-break:break-all">${m.folder}</div></div>
    <div><div class="small muted">Reports loaded</div><b>${m.files}</b></div></div></div>
  <div class="card flush"><div class="table-wrap"><table><thead><tr><th>File</th><th>Platform</th><th>Release / build</th><th>Execution</th><th>Executed</th><th>Result</th><th>Pass rate</th><th></th></tr></thead><tbody>
    ${ex.map((e) => html`<tr><td style="max-width:320px;word-break:break-word">${e.file}</td><td>${platTag(e.platform)}</td><td>${e.release}<div class="small muted">${e.build}</div></td>
      <td><span class="key">${e.executionKey || '–'}</span><div class="small muted">Plan ${e.testPlan || '–'}</div></td>
      <td class="nowrap small">${fmtDate(e.started)}<br>${fmtDate(e.finished)}</td>
      <td style="min-width:150px">${statusBar(e.counts, true)}<div class="small muted" style="margin-top:3px">${e.counts.PASS} pass · ${e.counts.FAIL} fail · ${e.counts.total - e.counts.PASS - e.counts.FAIL} other</div></td>
      <td><b>${fmtPct(e.passRate)}</b></td><td>${e.current ? html`<span class="badge b-low">latest</span>` : html`<span class="badge b-none">history</span>`}</td></tr>`)}</tbody></table></div></div>
  ${m.errors.length ? html`<div class="card" style="margin-top:16px"><div class="card-head"><h2>Files with problems</h2></div>${m.errors.map((e) => html`<div class="small"><b>${e.file}</b> – ${e.message}</div>`)}</div>` : ''}
  <div class="card" style="margin-top:16px"><div class="card-head"><h2>Naming convention</h2></div>
    <div class="small muted">Platform and release are read from the file name, e.g. <span class="mono">Execution Smoke ePA - 2026_Madrid_Beta1 - iOS KBS.docx</span>.
    Files with the same release form one trend point; a new release name (e.g. <span class="mono">Beta2</span>) extends the trend. For each platform, the most recent execution is treated as “current”.</div></div>`;
}

// ------------------------------------------------------------------ drawer
function openTest(key, execId) {
  S.drawer = { key, execId: execId || null, data: null, loading: true, error: null };
  paintDrawer();
  fetchDetail(true);
}
async function fetchDetail(first) {
  const tok = ++S.tok, key = S.drawer && S.drawer.key;
  if (!key) return;
  try {
    const r = await api('/api/test/' + encodeURIComponent(key));
    if (tok !== S.tok || !S.drawer) return;
    S.drawer.data = r; S.drawer.loading = false; S.drawer.error = null;
    if (!S.drawer.execId || !r.runs.find((x) => x.execId === S.drawer.execId)) {
      const bad = [...r.runs].reverse().find((x) => x.status !== 'PASS');
      S.drawer.execId = (bad || r.runs[r.runs.length - 1]).execId;
    }
  } catch (e) {
    if (tok !== S.tok || !S.drawer) return;
    if (first || !S.drawer.data) { S.drawer.loading = false; S.drawer.error = 'Test details are not available (report changed or removed).'; }
  }
  paintDrawer();
}
const refreshDrawer = () => fetchDetail(false);
function closeDrawer() { S.drawer = null; S.tok++; paintDrawer(); }

function paintDrawer() {
  let root = $('#drawer-root');
  if (!root) { root = document.createElement('div'); root.id = 'drawer-root'; document.body.appendChild(root); }
  const dr = S.drawer;
  if (!dr) { root.innerHTML = ''; document.body.style.overflow = ''; return; }
  document.body.style.overflow = 'hidden';
  const t = tById(dr.key);
  const body = dr.loading ? html`<div class="spinner"></div>` : dr.error ? html`<div class="banner err">${dr.error}</div>` : drawerBody(t, dr.data, dr.execId);
  const scroll = $('.drawer-body', root); const st = scroll ? scroll.scrollTop : 0;
  root.innerHTML = html`<div class="scrim" data-act="close"></div>
    <aside class="drawer" role="dialog" aria-modal="true" aria-label="Test details ${dr.key}">
      <div class="drawer-head"><div class="grow"><div class="row" style="gap:8px"><span class="key">${dr.key}</span>${t ? html`<span class="tag">${t.area}</span>${levelBadge(t.level)}` : ''}</div>
        <h2 style="font-size:18px;margin-top:4px">${t ? t.summary : dr.key}</h2></div><button class="x" data-act="close" aria-label="Close">×</button></div>
      <div class="drawer-body">${body}</div></aside>`.s;
  const nb = $('.drawer-body', root); if (nb && dr.data) nb.scrollTop = st;
}

function drawerBody(t, data, execId) {
  const run = data.runs.find((r) => r.execId === execId) || data.runs[data.runs.length - 1];
  const plats = S.data.summary.platforms;
  const reasons = t ? t.reasons : [];
  return html`
  <div class="card"><div class="card-head"><h3>${reasons.length ? 'Why this test needs attention' : 'Assessment'}</h3>${t ? html`<span class="grow"></span><span class="score ${t.level}" style="width:auto;padding:0 12px;height:30px;font-size:14px">${t.score}</span>` : ''}</div>
    ${reasons.length ? html`<ul class="reasons">${reasons.map((r) => html`<li><span class="pts">+${r.points}</span><span>${r.text}${r.platform ? html` <span class="muted">(${platLabel(r.platform)})</span>` : ''}</span></li>`)}</ul>`
      : html`<div class="muted">No findings – passed in all executions without open defects or skipped steps.</div>`}
    ${t ? html`<div class="row small muted" style="margin-top:10px">Current: ${plats.map((p) => html`<span>${platTag(p)} ${t.current[p] ? badge(t.current[p]) : html`<span class="badge b-none">not run</span>`}</span>`)}</div>` : ''}</div>

  <div><div class="small muted" style="margin-bottom:6px">Execution history – select a report</div>
    <div class="timeline">${data.runs.map((r) => html`<button class="tl ${r.execId === run.execId ? 'active' : ''}" data-act="sel-exec" data-exec="${r.execId}">
      <div class="t1">${platTag(r.platform)}${badge(r.status)}</div><div class="t2">${fmtDate(r.startedOn || r.ts)}</div></button>`)}</div></div>

  <div class="card"><dl class="kv">
    <dt>Report</dt><dd>${run.file}</dd><dt>Build</dt><dd>${run.build || '–'}</dd>
    <dt>Status</dt><dd>${badge(run.status)} <span class="muted small">steps: ${stepSummary(run.stepCounts)}</span></dd>
    <dt>Executed by</dt><dd>${run.executedBy || '–'}${run.assignee && run.assignee !== run.executedBy ? html` <span class="muted">(assignee ${run.assignee})</span>` : ''}</dd>
    <dt>Started</dt><dd>${fmtDate(run.startedOn)}</dd><dt>Finished</dt><dd>${fmtDate(run.finishedOn)}</dd>
    <dt>Test sets</dt><dd>${run.testSets.length ? run.testSets.map((s) => html`<span class="tag">${s}</span> `) : '–'}</dd>
    <dt>Defects</dt><dd>${run.defects.length ? run.defects.map((x) => html`<div><span class="defect">${x.key}</span> ${x.summary}</div>`) : 'None'}</dd>
    <dt>Evidences</dt><dd>${run.evidences}</dd></dl></div>

  ${run.comment ? html`<div class="card"><h3 style="margin-bottom:6px">Comment</h3><div class="pre">${run.comment}</div></div>` : ''}

  <div class="card flush"><div style="padding:14px 18px 8px"><h3>Test steps (${run.steps.length})</h3></div>
    ${run.steps.length ? html`<div class="table-wrap"><table class="steps"><thead><tr><th>#</th><th>Action</th><th>Expected result</th><th>Defect</th><th>Status</th></tr></thead><tbody>
      ${run.steps.map((s) => html`<tr class="${s.status === 'FAIL' ? 's-fail' : s.status === 'TODO' ? 's-todo' : ''}"><td>${s.n}</td><td class="pre">${s.action}${s.data ? html`<div class="small muted">Data: ${s.data}</div>` : ''}${s.comment ? html`<div class="small"><b>Comment:</b> ${s.comment}</div>` : ''}</td>
        <td class="pre">${s.expected}</td><td>${defectTags(s.defects)}</td><td>${badge(s.status)}</td></tr>`)}</tbody></table></div>` : html`<div class="empty">No step details in this report.</div>`}</div>

  ${run.requirements.length ? html`<div class="card"><h3 style="margin-bottom:8px">Linked requirements (${run.requirements.length})</h3>${run.requirements.map((q) => html`<div style="margin-bottom:4px"><span class="key">${q.key}</span> ${q.summary}</div>`)}</div>` : ''}
  ${run.preCondition && run.preCondition !== 'None' || run.description ? html`<div class="card"><h3 style="margin-bottom:6px">Description</h3>
    ${run.preCondition && run.preCondition !== 'None' ? html`<div class="small muted">Pre-condition</div><div class="pre">${run.preCondition}</div>` : ''}<div class="pre">${run.description}</div></div>` : ''}`;
}
const stepSummary = (c) => STATUS_ORDER.filter((s) => c[s]).map((s) => `${c[s]} ${STATUS_LABEL[s].toLowerCase()}`).join(' · ') || 'none';

// ------------------------------------------------------------------ export
function csvCell(v) { let s = String(v ?? ''); if (/^[=+\-@\t\r]/.test(s)) s = "'" + s; return '"' + s.replace(/"/g, '""') + '"'; }
function retestRows() {
  const plats = S.data.summary.platforms;
  return retestList().map((t) => [t.key, t.summary, t.area, t.score, LEVEL_LABEL[t.level], ...plats.map((p) => t.current[p] || 'not run'), t.defects.join(' '), [...new Set(t.reasons.map((r) => r.text))].join('; ')]);
}
function exportCsv() {
  const plats = S.data.summary.platforms;
  const rows = [['Key', 'Title', 'Area', 'Score', 'Level', ...plats.map(platLabel), 'Defects', 'Findings'], ...retestRows()];
  const blob = new Blob(['\ufeff' + rows.map((r) => r.map(csvCell).join(';')).join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = `retest-plan-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}
async function copyList() {
  const text = retestRows().map((r) => `${r[0]}  [${r[4]}]  ${r[1]}  (${r[2]})`).join('\n');
  try { await navigator.clipboard.writeText(text); toast('Copied', `${retestRows().length} test(s) copied to clipboard`); }
  catch (_) { toast('Copy not possible', 'Use “Export CSV” instead.'); }
}

// ------------------------------------------------------------------ events
function setTab(tab) {
  if (!TABS.some((t) => t[0] === tab)) tab = 'overview';
  S.tab = tab;
  if (location.hash !== '#/' + tab) history.replaceState(null, '', '#/' + tab);
  render();
}
function fillResults() {
  const box = $('#results'); if (!box) return;
  box.innerHTML = val(S.tab === 'retest' ? retestResults() : S.tab === 'release' ? relResults() : testsResults());
}

document.addEventListener('click', (ev) => {
  const el = ev.target.closest('[data-act]');
  if (!el) return;
  const a = el.dataset.act;
  if (a === 'open' || a === 'sel-exec') ev.preventDefault();
  switch (a) {
    case 'tab': setTab(el.dataset.tab); window.scrollTo(0, 0); break;
    case 'open': openTest(el.dataset.key); break;
    case 'close': closeDrawer(); break;
    case 'sel-exec': if (S.drawer) { S.drawer.execId = el.dataset.exec; paintDrawer(); } break;
    case 'metric': S.metric = el.dataset.m; render(); break;
    case 'sort': S.sort = { col: el.dataset.col, dir: S.sort.col === el.dataset.col ? -S.sort.dir : (el.dataset.col === 'score' ? -1 : 1) }; render(); break;
    case 'toggle-area': S.openAreas.has(el.dataset.name) ? S.openAreas.delete(el.dataset.name) : S.openAreas.add(el.dataset.name); render(); break;
    case 'goto-area': setTab('areas'); { const t = document.getElementById('area-' + encodeURIComponent(el.dataset.name)); if (t) t.scrollIntoView({ block: 'center' }); } break;
    case 'csv': exportCsv(); break;
    case 'copy': copyList(); break;
    case 'reload': location.reload(); break;
  }
});
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape' && S.drawer) { closeDrawer(); return; }
  if ((ev.key === 'Enter' || ev.key === ' ') && ev.target.matches && ev.target.matches('[data-act][tabindex]')) { ev.preventDefault(); ev.target.click(); }
});
function onFilter(ev) {
  const el = ev.target.closest('[data-f]');
  if (!el) return;
  const f = S.f[el.dataset.scope];
  f[el.dataset.f] = el.type === 'checkbox' ? el.checked : el.value;
  if (el.dataset.f === 'all') render(); else fillResults();
}
document.addEventListener('input', onFilter);
document.addEventListener('change', (ev) => { if (ev.target.tagName !== 'INPUT' || ev.target.type === 'checkbox') onFilter(ev); });
window.addEventListener('hashchange', () => { const t = location.hash.replace('#/', ''); if (t !== S.tab && S.data) setTab(t); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });

// ------------------------------------------------------------------ start
async function start() {
  const t = location.hash.replace('#/', '');
  if (TABS.some((x) => x[0] === t)) S.tab = t;
  try { await loadState(); S.online = true; S.lastOk = new Date(); paintLive(false); }
  catch (e) { $('#app').innerHTML = html`<main><div class="banner err"><div><b>The server is not reachable.</b> Start it with <span class="mono">python server.py</span> and reload.</div></div></main>`.s; }
  setInterval(poll, 3000);
}
document.addEventListener('DOMContentLoaded', start);   // fires after all deferred scripts (release.js) have run
