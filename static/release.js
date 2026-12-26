'use strict';
/* Release coverage + Settings views.
   Loaded after app.js and shares its helpers (html, esc, S, api, head, badge, levelBadge, platTag, toast, openTest ...). */

// ------------------------------------------------------------------ vocabulary
const CV = {
  verified: ['Verified', 'Covered by a smoke test that passed on the affected platform(s) - no extra action needed.'],
  failing: ['Failing', 'Covered by a smoke test that does not pass - retest after the fix is delivered.'],
  specified: ['Test case exists', 'A matching test case exists but was not part of the smoke run - include it in the regression run.'],
  drafted: ['Draft only', 'Only a generated draft exists - review, complete and execute it.'],
  partial: ['Partly covered', 'Only loosely related tests exist - extend an existing test or create a new one.'],
  gap: ['No coverage', 'No test covers this change - create a test case.'],
  technical: ['Technical', 'Platform / SDK / branding change - run the complete smoke suite on the affected platform.'],
  outside: ['Outside ePA', 'Outside the ePA app scope (Sek IDP, eRP, TI-Messenger) - covered by other test suites.'],
};
const CV_ORDER = ['verified', 'failing', 'specified', 'drafted', 'partial', 'gap'];
const CV_SORT = ['gap', 'partial', 'drafted', 'failing', 'specified', 'verified', 'technical', 'outside'];
const KIND = { feature: 'Feature', closed: 'Fixed', open: 'Known defect', branding: 'Branding' };
const MAX_ROWS = 600;

S.rel = { id: '', data: null, loading: false, error: '', again: false, sel: new Set(), preview: null, busy: false, fmt: 'csv', save: false, msg: null };
S.f.rel = { q: '', status: '', area: '', kind: '', plat: '' };
S.itemDrawer = null;
S.set = { data: null, form: {}, loading: false, error: '', busy: false, msg: null, browse: null };

const cvBadge = (s) => html`<span class="badge cv-${s}">${(CV[s] || [s])[0]}</span>`;
function cvBar(counts, big = false) {
  const total = CV_ORDER.reduce((a, s) => a + (counts[s] || 0), 0);
  if (!total) return html`<div class="bar ${big ? 'lg' : ''}"></div>`;
  return html`<div class="bar ${big ? 'lg' : ''}">${CV_ORDER.filter((s) => counts[s]).map((s) =>
    html`<span class="cvb-${s}" style="width:${(100 * counts[s] / total).toFixed(2)}%" title="${CV[s][0]}: ${counts[s]}"></span>`)}</div>`;
}
const userError = (m) => { const e = new Error(m); e.user = true; return e; };
async function postJson(path, body) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 30000);
  try {
    return await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: ctl.signal });
  } catch (_) { throw userError('The server is not reachable.'); } finally { clearTimeout(timer); }
}
async function errorOf(r) {
  try { const j = await r.json(); if (j && typeof j.error === 'string') return j.error; } catch (_) { /* not json */ }
  return 'The request failed.';
}

// ------------------------------------------------------------------ loading
function relCurrentId() {
  const list = (S.data && S.data.releases) || [];
  if (S.rel.id && list.some((r) => r.id === S.rel.id)) return S.rel.id;
  return list.length ? list[list.length - 1].id : '';
}
async function loadRelease() {
  const R = S.rel, id = relCurrentId();
  if (!id) { R.data = null; return; }
  if (R.loading) { R.again = true; return; }
  R.loading = true; R.again = false; R.error = '';
  try {
    const d = await api('/api/release/' + id);
    R.data = d;
    const ok = new Set(d.items.filter((i) => i.status !== 'technical').map((i) => i.uid));
    R.sel = new Set([...R.sel].filter((u) => ok.has(u)));
  } catch (e) {
    R.error = 'The release analysis is not available (the file changed or was removed). It will be retried when the data changes.';
    if (!R.data || R.data.release.id !== id) R.data = null;
  }
  R.loading = false;
  if (R.again || (R.data && R.data.release.id !== relCurrentId())) { R.error = ''; return loadRelease(); }
  if (S.tab === 'release') render();
  if (S.itemDrawer) paintItemDrawer();
}
function relOnState() {          // called after every state reload
  if (S.tab === 'release' || S.rel.data) { S.rel.error = ''; loadRelease(); }
  if (S.tab === 'settings') loadSettings(true);
}

// ------------------------------------------------------------------ release view
function relEmpty() {
  const s = (S.meta.sources || {}).release || {};
  return html`${head('Release coverage', 'How well do the existing tests cover the new and changed functionality of a release?')}
  <div class="card empty"><b>No release notes found yet</b>Drop the release-notes PDF export of a release into<br><span class="mono">${s.folder || 'the release notes folder'}</span><br>– it is analysed automatically.
    <div style="margin-top:12px"><button class="btn" data-act="tab" data-tab="settings">Folder settings</button></div></div>`;
}
function relSelector(rels) {
  return html`<label class="small muted" for="rel-id">Release</label><select class="input" id="rel-id" data-relsel="1">${[...rels].reverse().map((r) =>
    html`<option value="${r.id}" ${r.id === relCurrentId() ? raw('selected') : ''}>${r.name}${r.date ? ' · ' + fmtDate(r.date, false) : ''}</option>`)}</select>`;
}
function relView() {
  const R = S.rel, rels = S.data.releases || [];
  if (!rels.length) return relEmpty();
  const sub = 'Judges how well existing tests cover the changes in the release notes and recommends what to regression-test.';
  if (R.error) return html`${head('Release coverage', sub, relSelector(rels))}<div class="banner err"><div>${R.error} <button class="btn" data-act="rel-retry">Retry</button></div></div>`;
  if (!R.data || R.data.release.id !== relCurrentId()) {
    if (!R.loading) loadRelease();
    return html`${head('Release coverage', sub, relSelector(rels))}<div class="spinner"></div>`;
  }
  const c = R.data, k = c.kpis, rl = c.release, b = c.basis;
  const crit = c.areas.filter((a) => a.level === 'critical').length, high = c.areas.filter((a) => a.level === 'high').length;
  return html`${head('Release coverage', sub, relSelector(rels))}
  <div class="card rel-info"><div class="row" style="align-items:flex-start;gap:24px">
    <div class="grow"><div class="row" style="gap:8px"><h2 style="font-size:18px">${rl.name}</h2>${rl.date ? html`<span class="tag">${fmtDate(rl.date, false)}</span>` : ''}${rl.epaVersion ? html`<span class="tag">ePA ${rl.epaVersion}</span>` : ''}${rl.productVersion ? html`<span class="tag">Product ${rl.productVersion}</span>` : ''}</div>
      <div class="small muted" style="margin-top:4px;word-break:break-word">${rl.file}</div>
      ${rl.builds.length ? html`<div class="small muted">${rl.builds.join(' · ')}</div>` : ''}</div>
    <div class="small basis"><div><b>${k.items}</b> items in the release notes · <b>${k.applicable}</b> assessed</div>
      <div>Compared with <b>${b.smokeTests}</b> smoke tests${b.executions.length ? html` (${b.executions.map((e) => platLabel(e.platform)).join(' + ')} · ${b.executions[0].release})` : ''} and <b>${b.libraryCases}</b> library cases from <b>${b.libraryFiles}</b> file(s)</div></div></div>
    ${b.matched ? '' : html`<div class="banner warn" style="margin:12px 0 0"><div>No smoke report belongs to this release yet – the most recent reports are used as a stand-in. Results become exact as soon as the reports named “${rl.name}” are added.</div></div>`}
    ${!c.checks.ok ? html`<div class="banner warn" style="margin:12px 0 0"><div><b>The release notes could not be read completely.</b> ${c.checks.failed.map((f) => html`${f.group}: ${f.declared} declared, ${f.parsed} found. `)}</div></div>` : ''}
    ${rl.warnings.length && c.checks.ok ? html`<div class="small muted" style="margin-top:8px">${rl.warnings.join(' · ')}</div>` : ''}</div>

  <div class="grid g-kpi g-kpi5" style="margin:16px 0">
    <div class="card kpi"><div class="grow"><div class="label">Coverage of changes</div><div class="value">${fmtPct(k.coverage)}</div><div class="meta">weighted by evidence · ${k.applicable} changes</div></div></div>
    <div class="card kpi"><div class="grow"><div class="label">Verified by smoke test</div><div class="value">${k.verified}<small> / ${k.applicable}</small></div><div class="meta">${fmtPct(k.verifiedPct)}${k.failing ? html` · <b style="color:var(--fail)">${k.failing} failing</b>` : ''}</div></div></div>
    <div class="card kpi click" data-act="rel-filter" data-status="gaps" tabindex="0"><div class="grow"><div class="label">Without full coverage</div><div class="value" style="color:${k.gap + k.partial ? 'var(--critical)' : 'var(--passed)'}">${k.gap + k.partial}</div><div class="meta">${k.gap} no coverage · ${k.partial} partly covered</div></div></div>
    <div class="card kpi"><div class="grow"><div class="label">Areas to regression-test</div><div class="value">${k.areasToTest}</div><div class="meta">${crit} critical · ${high} high</div></div></div>
    <div class="card kpi"><div class="grow"><div class="label">Known open defects</div><div class="value">${k.openDefects}</div><div class="meta">listed as open in the release notes</div></div></div>
  </div>

  <div class="card" style="margin-bottom:16px"><div class="card-head"><h2>Coverage of the new functionality</h2><span class="sub">each change classified by the best matching test</span></div>
    ${cvBar(k, true)}
    <div class="legend cv-legend">${CV_ORDER.map((s) => html`<span><i class="pdot cvb-${s}"></i>${CV[s][0]} <b>${k[s]}</b></span>`)}</div>
    <div class="small muted" style="margin-top:8px">${k.technical ? `${k.technical} technical change(s) (SDK / platform / branding) and ` : ''}${k.outside ? `${k.outside} item(s) outside the ePA app (${c.outside.map((o) => `${o.scope}: ${o.count}`).join(', ')}) are not part of the percentages.` : 'no items outside the ePA app.'}</div></div>

  ${regressionCard(c)}
  <div id="relpanel" class="card gen-panel">${relPanel()}</div>
  <div class="card flush" id="rel-items" style="margin-top:16px"><div class="toolbar">
    <input id="rel-q" class="input search" type="search" placeholder="Search key, title, text …" value="${S.f.rel.q}" data-f="q" data-scope="rel" autocomplete="off">
    <select class="input" id="rel-status" data-f="status" data-scope="rel">${[['', 'Any status'], ['gaps', 'Without full coverage'], ...Object.keys(CV).map((s) => [s, CV[s][0]])].map(([v, l]) => html`<option value="${v}" ${v === S.f.rel.status ? raw('selected') : ''}>${l}</option>`)}</select>
    <select class="input" id="rel-area" data-f="area" data-scope="rel"><option value="">All areas</option>${relAreaNames(c).map((a) => html`<option value="${a}" ${a === S.f.rel.area ? raw('selected') : ''}>${a}</option>`)}</select>
    <select class="input" id="rel-kind" data-f="kind" data-scope="rel"><option value="">Any type</option>${Object.entries(KIND).map(([v, l]) => html`<option value="${v}" ${v === S.f.rel.kind ? raw('selected') : ''}>${l}</option>`)}</select>
    <select class="input" id="rel-plat" data-f="plat" data-scope="rel"><option value="">Any platform</option><option value="ios" ${S.f.rel.plat === 'ios' ? raw('selected') : ''}>iOS</option><option value="android" ${S.f.rel.plat === 'android' ? raw('selected') : ''}>Android</option></select>
    <span class="grow"></span><span id="rel-count" class="muted small"></span></div>
    <div class="table-wrap" id="results"></div></div>
  <div class="card" style="margin-top:16px"><div class="card-head"><h2>How the judgement works</h2></div>
    <div class="small muted rel-how">Every change in the release notes is reduced to topics (e.g. documents, representatives, consent) and compared with the smoke tests and the test-case library.
      A <b>strong match</b> in a smoke run gives <i>verified</i> (all passed) or <i>failing</i>; a strong match in the library gives <i>test case exists</i>; weaker overlaps give <i>partly covered</i>; otherwise <i>no coverage</i>.
      The area priority adds up the uncovered changes (features count 3×, known defects 2×, fixes 1×) plus open defects and failing smoke tests.
      Topics and areas can be extended in <span class="mono">areas.json</span>; generated drafts are marked <span class="mono">[ENTWURF]</span> and never count as verified.</div></div>`;
}
const relAreaNames = (c) => [...new Set([...c.areas.map((a) => a.name), ...c.items.map((i) => i.area)])].sort((a, b) => a.localeCompare(b));

function regressionCard(c) {
  return html`<div class="card flush" id="rel-areas" style="margin-bottom:16px"><div class="card-head" style="padding:16px 18px 10px"><h2>Recommended regression scope</h2><span class="sub">areas ranked by priority</span></div>
    ${c.globalActions.length ? html`<div class="global-actions">${c.globalActions.map((g) => html`<div class="ga"><span class="badge b-high">Always</span><span>${g.text}</span></div>`)}</div>` : ''}
    ${c.areas.length ? html`<div class="table-wrap"><table class="area-table"><thead><tr><th>Priority</th><th>Area</th><th>Changes</th><th style="min-width:170px">Coverage</th><th>Smoke tests</th><th style="min-width:300px">What to do</th><th></th></tr></thead><tbody>
      ${c.areas.map((a) => html`<tr><td class="nowrap">${levelBadge(a.level)}<div class="small muted">score ${a.score}</div></td>
        <td><b>${a.name}</b>${a.platforms.length ? html`<div class="small muted">${a.platforms.map(platLabel).join(' + ')}</div>` : ''}</td>
        <td class="small">${a.items}<div class="muted">${a.features ? a.features + ' feature · ' : ''}${a.closed} fixed · ${a.open} open</div></td>
        <td>${cvBar(a.counts)}<div class="small muted" style="margin-top:3px">${fmtPct(a.coverage)} · ${a.counts.gap + a.counts.partial} without full coverage</div></td>
        <td class="small">${a.smokeTests.length}${a.smokeFailing.length ? html`<div style="color:var(--fail);font-weight:600">${a.smokeFailing.length} failing</div>` : ''}</td>
        <td><ul class="todo-list">${a.actions.map((x) => html`<li>${x}</li>`)}</ul></td>
        <td class="nowrap"><button class="btn sm" data-act="rel-area" data-name="${a.name}">Changes</button> ${a.gapItems.length ? html`<button class="btn sm" data-act="rel-selarea" data-name="${a.name}" title="Select the uncovered changes of this area for test-case creation">Select gaps</button>` : ''}</td></tr>`)}</tbody></table></div>`
      : html`<div class="empty"><b>No assessable changes</b>This release contains no ePA changes that can be compared with tests.</div>`}</div>`;
}

// ------------------------------------------------------------------ items table
function relItems() {
  const f = S.f.rel, q = f.q.trim().toLowerCase();
  return S.rel.data.items.filter((i) =>
    (!f.status || (f.status === 'gaps' ? i.status === 'gap' || i.status === 'partial' : i.status === f.status)) &&
    (!f.area || i.area === f.area) && (!f.kind || i.kind === f.kind) && (!f.plat || i.platforms.includes(f.plat)) &&
    (!q || `${i.key} ${i.summary} ${i.origId} ${i.notes}`.toLowerCase().includes(q)))
    .sort((a, b) => CV_SORT.indexOf(a.status) - CV_SORT.indexOf(b.status) || b.weight - a.weight || a.key.localeCompare(b.key));
}
function relResults() {
  if (!S.rel.data) return '';
  const all = S.rel.data.items, list = relItems(), shown = list.slice(0, MAX_ROWS);
  const cnt = $('#rel-count'); if (cnt) cnt.textContent = `${list.length} of ${all.length} items`;
  if (!list.length) return html`<div class="empty"><b>No items match</b>Adjust the filters.</div>`;
  const pickable = shown.filter((i) => i.status !== 'technical');
  const allSel = pickable.length && pickable.every((i) => S.rel.sel.has(i.uid));
  return html`<table class="rel-table"><thead><tr><th class="cb"><input type="checkbox" data-sel-all="1" aria-label="Select all shown" ${allSel ? raw('checked') : ''}></th><th>Status</th><th>Key</th><th>Change</th><th>Area</th><th>Type</th><th>Platform</th><th>Best matching test</th></tr></thead><tbody>
    ${shown.map((i) => { const m = i.matches[0]; return html`<tr class="click ${S.rel.sel.has(i.uid) ? 'sel' : ''}" data-act="rel-item" data-uid="${i.uid}" tabindex="0">
      <td class="cb"><input type="checkbox" data-sel="${i.uid}" aria-label="Select ${i.key}" ${S.rel.sel.has(i.uid) ? raw('checked') : ''} ${i.status === 'technical' ? raw('disabled') : ''}></td>
      <td>${cvBadge(i.status)}</td><td class="key">${i.key}</td>
      <td><div class="sum">${i.summary}</div></td><td><span class="tag">${i.area}</span></td>
      <td class="small nowrap">${KIND[i.kind] || i.kind}${i.scope !== 'ePA' ? html`<div class="muted">${i.scope}</div>` : ''}</td>
      <td class="nowrap">${i.platforms.length ? i.platforms.map((p) => platTag(p)) : html`<span class="muted small">–</span>`}</td>
      <td class="small">${m ? html`<div class="sum" title="${m.title}">${m.src === 'smoke' ? html`<span class="key">${m.key}</span> ` : ''}${m.title}</div><div class="muted">${Math.round(m.score * 100)}% match${i.matchCount > 1 ? ` · +${i.matchCount - 1} more` : ''}</div>` : html`<span class="muted">none</span>`}</td></tr>`; })}</tbody></table>
    ${list.length > shown.length ? html`<div class="empty small">Showing the first ${MAX_ROWS} of ${list.length} items – narrow the filters.</div>` : ''}`;
}

// ------------------------------------------------------------------ selection + test case creation
const relItemByUid = (uid) => (S.rel.data ? S.rel.data.items.find((i) => i.uid === uid) : null);
function relPanel() {
  const R = S.rel, c = R.data, n = R.sel.size;
  if (!c) return '';
  const tcs = (S.meta.sources || {}).testcase || {};
  const gaps = c.items.filter((i) => i.status === 'gap').length, part = c.items.filter((i) => i.status === 'partial').length;
  const msg = R.msg ? html`<div class="banner ${R.msg.type === 'ok' ? 'info' : 'err'}" style="margin:12px 0 0"><div>${R.msg.text}</div></div>` : '';
  const pv = R.preview;
  return html`<div class="card-head"><h2>Create test cases from the release notes</h2><span class="sub">select changes in the table below – draft test cases are generated for them</span></div>
    <div class="gen-row">
      <button class="btn sm" data-act="rel-sel" data-kind="uncovered" ${gaps + part ? '' : raw('disabled')}>Select all without full coverage (${gaps + part})</button>
      <button class="btn sm" data-act="rel-sel" data-kind="gap" ${gaps ? '' : raw('disabled')}>Only “no coverage” (${gaps})</button>
      <button class="btn sm" data-act="rel-sel" data-kind="shown">Select shown</button>
      <button class="btn sm" data-act="rel-sel" data-kind="none" ${n ? '' : raw('disabled')}>Clear</button>
      <span class="grow"></span><span class="sel-count"><b>${n}</b> selected</span></div>
    <div class="gen-row" style="margin-top:10px">
      <label class="small muted" for="rel-fmt">Format</label>
      <select class="input" id="rel-fmt" data-gen="fmt"><option value="csv" ${R.fmt === 'csv' ? raw('selected') : ''}>Tosca / Jira CSV</option><option value="docx" ${R.fmt === 'docx' ? raw('selected') : ''}>Word (.docx)</option></select>
      <label class="chk"><input type="checkbox" id="rel-save" data-gen="save" ${R.save ? raw('checked') : ''} ${tcs.ok ? '' : raw('disabled')}> also save in the test case folder${tcs.ok ? '' : ' (not accessible)'}</label>
      <span class="grow"></span>
      <button class="btn" data-act="rel-preview" ${n && !R.busy ? '' : raw('disabled')}>Preview</button>
      <button class="btn primary" data-act="rel-create" ${n && !R.busy ? '' : raw('disabled')}>${R.busy ? 'Working …' : 'Create & download'}</button></div>
    <div class="small muted" style="margin-top:8px">Generated cases are marked <span class="mono">[ENTWURF]</span> (draft): they contain the expected behaviour derived from the release note and must be reviewed before use.</div>
    ${msg}
    ${pv ? html`<div class="preview"><div class="small" style="margin-bottom:6px"><b>${pv.count}</b> test case(s) with <b>${pv.steps}</b> step(s)${pv.count > pv.cases.length ? ` – first ${pv.cases.length} shown` : ''}</div>
      ${pv.cases.map((t) => html`<details class="pv-case"><summary>${t.title}</summary>
        <div class="small muted" style="margin:6px 0">${t.pre}</div>
        <table class="steps"><thead><tr><th>#</th><th>Action</th><th>Expected result</th></tr></thead><tbody>${t.steps.map((s, i) => html`<tr><td>${i + 1}</td><td class="pre">${s.action}</td><td class="pre">${s.expected}</td></tr>`)}</tbody></table></details>`)}</div>` : ''}`;
}
function paintPanel() { const el = $('#relpanel'); if (el) el.innerHTML = val(relPanel()); }
function relSelChanged() { S.rel.preview = null; S.rel.msg = null; paintPanel(); }
function relSelect(kind) {
  const R = S.rel; if (!R.data) return;
  const pick = (fn) => R.data.items.filter(fn).map((i) => i.uid);
  if (kind === 'none') R.sel.clear();
  else if (kind === 'shown') relItems().filter((i) => i.status !== 'technical').slice(0, MAX_ROWS).forEach((i) => R.sel.add(i.uid));
  else pick((i) => kind === 'gap' ? i.status === 'gap' : i.status === 'gap' || i.status === 'partial').forEach((u) => R.sel.add(u));
  R.preview = null; R.msg = null;
  fillResults(); paintPanel();
}
async function relGenerate(preview) {
  const R = S.rel;
  if (R.busy || !R.data || !R.sel.size) return;
  if (R.sel.size > 400) { R.msg = { type: 'err', text: 'Please select at most 400 items at a time.' }; paintPanel(); return; }
  R.busy = true; R.msg = null; paintPanel();
  const body = { releaseId: R.data.release.id, uids: [...R.sel], format: R.fmt };
  try {
    if (preview) {
      const r = await postJson('/api/generate', { ...body, preview: true });
      if (!r.ok) throw userError(await errorOf(r));
      R.preview = await r.json();
    } else {
      const r = await postJson('/api/generate', { ...body, save: R.save });
      if (!r.ok) throw userError(await errorOf(r));
      const blob = await r.blob();
      const m = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '');
      const name = m && /^[\w.\-]{1,120}$/.test(m[1]) ? m[1] : `testcases.${R.fmt}`;
      const saved = r.headers.get('X-Saved-As') || '', count = r.headers.get('X-Case-Count') || R.sel.size;
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob); a.download = name;
      document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      R.msg = { type: 'ok', text: `${count} draft test case(s) downloaded as ${name}.${saved ? ` A copy was saved in the test case folder as ${saved} – it is picked up automatically.` : ''}` };
      toast('Test cases created', `${count} draft(s) · ${saved || name}`);
    }
  } catch (e) {
    R.msg = { type: 'err', text: e.user ? e.message : 'The test cases could not be created.' };
    if (!e.user) console.error(e);
  }
  R.busy = false; paintPanel();
}

// ------------------------------------------------------------------ item drill-down
function openItem(uid) { S.itemDrawer = { uid, kase: null }; paintItemDrawer(); }
function closeItem() { S.itemDrawer = null; paintItemDrawer(); }
async function loadCase(id) {
  const d = S.itemDrawer; if (!d) return;
  d.kase = { id, loading: true };
  paintItemDrawer();
  try { const r = await api('/api/case/' + encodeURIComponent(id)); if (S.itemDrawer === d) d.kase = { id, data: r }; }
  catch (_) { if (S.itemDrawer === d) d.kase = { id, error: 'The test case is not available (file changed or removed).' }; }
  paintItemDrawer();
}
function paintItemDrawer() {
  let root = $('#item-root');
  if (!root) { root = document.createElement('div'); root.id = 'item-root'; document.body.appendChild(root); }
  const d = S.itemDrawer;
  if (!d) { root.innerHTML = ''; if (!S.drawer) document.body.style.overflow = ''; return; }
  document.body.style.overflow = 'hidden';
  const it = relItemByUid(d.uid);
  const scroll = $('.drawer-body', root), st = scroll ? scroll.scrollTop : 0;
  root.innerHTML = html`<div class="scrim" data-act="item-close"></div>
    <aside class="drawer" role="dialog" aria-modal="true" aria-label="Change details ${it ? it.key : ''}">
      <div class="drawer-head"><div class="grow">${it ? html`<div class="row" style="gap:8px"><span class="key">${it.key}</span>${cvBadge(it.status)}<span class="tag">${it.area}</span><span class="tag">${KIND[it.kind] || it.kind}</span></div>
        <h2 style="font-size:18px;margin-top:4px">${it.summary}</h2>` : html`<h2 style="font-size:18px">Change details</h2>`}</div>
        <button class="x" data-act="item-close" aria-label="Close">×</button></div>
      <div class="drawer-body">${it ? itemBody(it, d) : html`<div class="banner warn"><div>This change is no longer part of the loaded release notes.</div></div>`}</div></aside>`.s;
  const nb = $('.drawer-body', root); if (nb) nb.scrollTop = st;
}
function itemBody(it, d) {
  const sel = S.rel.sel.has(it.uid), k = d.kase;
  const smokeStatus = (m) => html`${['ios', 'android'].filter((p) => m.status[p]).map((p) => html`<span>${platTag(p)} ${badge(m.status[p])}</span> `)}`;
  return html`
  <div class="card"><div class="card-head"><h3>Assessment</h3></div>
    <div class="cv-assess cv-${it.status}"><b>${CV[it.status][0]}</b> – ${CV[it.status][1]}</div>
    ${it.noTopic ? html`<div class="small muted" style="margin-top:8px">No known topic was recognised in this change, so it cannot be matched automatically – judge it manually or add keywords in areas.json.</div>` : ''}
    <div class="row" style="margin-top:12px">${it.status === 'technical' ? '' : html`<button class="btn ${sel ? '' : 'primary'}" data-act="item-toggle">${sel ? 'Remove from test case creation' : 'Select for test case creation'}</button>`}
      <button class="btn" data-act="rel-area" data-name="${it.area}">Show area “${it.area}”</button></div></div>

  <div class="card"><dl class="kv">
    <dt>Type</dt><dd>${KIND[it.kind] || it.kind}${it.openStatus ? html` <span class="muted">· ${it.openStatus}</span>` : ''}</dd>
    <dt>Scope</dt><dd>${it.scope}</dd>
    <dt>Platforms</dt><dd>${it.platforms.length ? it.platforms.map((p) => platTag(p)) : '–'}</dd>
    <dt>Original ID</dt><dd>${it.origId || '–'}</dd>
    <dt>Fix version</dt><dd>${it.fixVersion || '–'}</dd>
    <dt>Topics</dt><dd>${it.concepts.length ? it.concepts.map((c) => html`<span class="tag">${c}</span> `) : html`<span class="muted">none recognised</span>`}</dd></dl></div>
  ${it.notes ? html`<div class="card"><h3 style="margin-bottom:6px">Release note</h3><div class="pre">${it.notes}</div></div>` : ''}

  <div class="card flush"><div style="padding:14px 18px 8px"><h3>Matching tests ${it.matchCount ? html`<span class="muted small">(${it.matches.length} of ${it.matchCount})</span>` : ''}</h3></div>
    ${it.matches.length ? html`<div class="table-wrap"><table class="steps"><thead><tr><th>Test</th><th>Match</th><th>Shared topics</th><th>Result</th><th></th></tr></thead><tbody>
      ${it.matches.map((m) => html`<tr><td><span class="tag">${m.src === 'smoke' ? 'Smoke' : 'Library'}</span>${m.draft ? html` <span class="tag">Draft</span>` : ''}
          <div>${m.src === 'smoke' ? html`<span class="key">${m.key}</span> ` : ''}${m.title}</div><div class="small muted">${m.file}</div></td>
        <td class="nowrap"><b>${Math.round(m.score * 100)}%</b><div class="small muted">${m.direct ? 'linked ticket' : m.strong ? 'strong' : 'weak'}</div></td>
        <td class="small">${m.shared.map((s) => html`<span class="tag">${s}</span> `)}</td>
        <td class="small">${m.src === 'smoke' ? smokeStatus(m) : html`<span class="muted">not in smoke run</span>`}</td>
        <td class="nowrap">${m.src === 'smoke' ? html`<button class="btn sm" data-act="open" data-key="${m.key}">Open</button>` : html`<button class="btn sm" data-act="item-case" data-id="${m.id}">Show</button>`}</td></tr>`)}</tbody></table></div>`
      : html`<div class="empty"><b>No matching test</b>${it.status === 'outside' ? 'This item belongs to another product area.' : it.status === 'technical' ? 'Technical changes are covered by running the full smoke suite.' : 'Create a test case for this change.'}</div>`}</div>
  ${k ? html`<div class="card flush"><div style="padding:14px 18px 8px"><h3>Test case</h3></div>${k.loading ? html`<div class="spinner"></div>` : k.error ? html`<div class="empty">${k.error}</div>` : caseBody(k.data)}</div>` : ''}`;
}
function caseBody(c) {
  return html`<div style="padding:0 18px 12px"><div class="ttl">${c.title}</div><div class="small muted">${c.file}${c.ref ? ' · ' + c.ref : ''}${c.draft ? ' · draft' : ''}</div>
    ${c.pre ? html`<div class="small" style="margin-top:6px"><b>Pre-condition:</b> <span class="pre">${c.pre}</span></div>` : ''}</div>
    ${c.steps.length ? html`<div class="table-wrap"><table class="steps"><thead><tr><th>#</th><th>Action</th><th>Expected result</th></tr></thead><tbody>${c.steps.map((s, i) => html`<tr><td>${i + 1}</td><td class="pre">${s.action}${s.data ? html`<div class="small muted">Data: ${s.data}</div>` : ''}</td><td class="pre">${s.expected}</td></tr>`)}</tbody></table></div>` : html`<div class="empty">No steps recorded.</div>`}`;
}

// ------------------------------------------------------------------ settings
const SRC = [
  ['smokeDir', 'smoke', 'Smoke test reports', 'Xray / Jira “Test Execution” Word reports (.docx) – drive Overview, Retest, Areas and Trends.'],
  ['releaseDir', 'release', 'Release notes', 'Release-notes PDF exports (.pdf) – one file per release, used for Release coverage.'],
  ['testcaseDir', 'testcase', 'Test cases', 'Test case library: Tosca / Jira CSV exports and Word test specifications (.csv, .docx). Generated test cases can be saved here.'],
];
async function loadSettings(quiet) {
  const T = S.set;
  if (T.loading || T.busy) return;
  T.loading = true;
  try {
    const d = await api('/api/settings');
    const first = !T.data;
    T.data = d; T.error = '';
    if (first || !Object.keys(T.form).length) T.form = { ...d.values };
  } catch (_) {
    if (!quiet || !T.data) T.error = 'The settings could not be loaded.';
  }
  T.loading = false;
  if (S.tab === 'settings') render();
}
function sourceStatus(key, label) {
  const s = ((S.meta && S.meta.sources) || {})[key];
  if (!s) return html`<span class="badge b-none">unknown</span>`;
  if (!s.folder) return html`<span class="badge b-none">not set</span>`;
  if (!s.ok) return html`<span class="badge b-FAIL">folder not accessible</span>`;
  return html`<span class="badge b-PASS">OK</span> <span class="small muted">${s.files} file(s) loaded${s.errors.length ? ` · ${s.errors.length} with problems` : ''}${s.pending.length ? ` · ${s.pending.length} being copied` : ''}</span>`;
}
function settingsView() {
  const T = S.set, d = T.data;
  const head_ = head('Settings', 'Folders the dashboard watches. New and changed files are picked up automatically – no restart needed.');
  if (!d) {
    if (!T.loading && !T.error) loadSettings(false);
    return html`${head_}${T.error ? html`<div class="banner err"><div>${T.error} <button class="btn" data-act="set-retry">Retry</button></div></div>` : html`<div class="spinner"></div>`}`;
  }
  const dirty = SRC.some(([k]) => (T.form[k] || '') !== (d.values[k] || ''));
  const atDefault = SRC.every(([k]) => d.values[k] === d.defaults[k]);
  return html`${head_}
  ${d.loadError ? html`<div class="banner warn"><div>${d.loadError}</div></div>` : ''}
  ${d.pdfSupport ? '' : html`<div class="banner err"><div><b>PDF support is not installed.</b> Release notes cannot be read. Run <span class="mono">pip install -r requirements.txt</span> and restart the dashboard.</div></div>`}
  <div class="card set-card">
    ${SRC.map(([k, sk, label, hint]) => html`<div class="set-row"><div class="set-label"><b>${label}</b><div class="small muted">${hint}</div></div>
      <div class="set-field"><div class="row" style="flex-wrap:nowrap"><input class="input grow mono" id="set-${k}" data-set="${k}" value="${T.form[k] || ''}" spellcheck="false" autocomplete="off" maxlength="480" placeholder="C:\\Folder\\...">
        <button class="btn" data-act="set-browse" data-key="${k}">Browse …</button></div>
        <div style="margin-top:6px">${sourceStatus(sk)}</div>
        ${((S.meta.sources || {})[sk] || { errors: [] }).errors.map((e) => html`<div class="small" style="color:var(--abort)">${e.file}: ${e.message}</div>`)}</div></div>`)}
    <div class="row" style="margin-top:6px"><button class="btn primary" data-act="set-save" ${dirty && !T.busy ? '' : raw('disabled')}>${T.busy ? 'Saving …' : 'Save and apply'}</button>
      <button class="btn" data-act="set-undo" ${dirty && !T.busy ? '' : raw('disabled')}>Discard changes</button>
      <button class="btn" data-act="set-reset" ${atDefault || T.busy ? raw('disabled') : ''}>Reset to defaults</button>
      ${T.msg ? html`<span class="set-msg ${T.msg.type}">${T.msg.text}</span>` : ''}</div></div>
  ${T.browse ? browser(T.browse) : ''}
  <div class="grid g-2" style="margin-top:16px">
    <div class="card"><div class="card-head"><h2>File naming for future releases</h2></div><div class="small muted rel-how">
      Release coverage links a release-notes PDF to the smoke reports by the <b>release name</b>. For example <span class="mono">[KBS Service-App] Madrid Beta 1- 29.10.2026 … .pdf</span> matches reports named
      <span class="mono">Execution Smoke ePA - 2026_Madrid_Beta1 - iOS KBS.docx</span>. For the next release just add the new PDF and its reports – it appears in the release selector and in the trends automatically.</div></div>
    <div class="card"><div class="card-head"><h2>Tuning the assessment</h2></div><div class="small muted rel-how">
      Functional areas and topics are defined in <span class="mono">areas.json</span> (<span class="mono">areas</span> and an optional <span class="mono">concepts</span> section with German / English keywords).
      Changes in that file are applied automatically. Settings are stored in <span class="mono">${d.settingsFile}</span>. Folder paths must be absolute local paths; network (UNC) paths need a mapped drive letter.</div></div>
  </div>`;
}
function browser(b) {
  return html`<div class="card browser"><div class="card-head"><h2>Choose folder</h2><span class="sub">${b.target ? SRC.find((s) => s[0] === b.target)[2] : ''}</span><span class="grow"></span>
    <button class="btn" data-act="set-browse-close">Cancel</button><button class="btn primary" data-act="set-browse-pick" ${b.path ? '' : raw('disabled')}>Use this folder</button></div>
    <div class="mono small crumb">${b.loading ? 'Loading …' : b.path || 'This computer'}</div>
    ${b.error ? html`<div class="banner err"><div>${b.error}</div></div>` : ''}
    <div class="dirs">${b.parent !== null && b.parent !== undefined && b.path ? html`<button class="dir" data-act="set-browse-go" data-path="${b.parent}">⬑ ..</button>` : ''}
      ${(b.dirs || []).map((x) => html`<button class="dir" data-act="set-browse-go" data-path="${x.path}">${x.name}</button>`)}
      ${b.dirs && !b.dirs.length && !b.error && !b.loading ? html`<div class="small muted" style="padding:8px">No sub-folders</div>` : ''}${b.truncated ? html`<div class="small muted" style="padding:8px">List truncated – type the path instead.</div>` : ''}</div></div>`;
}
async function browseTo(path, fallback) {
  const b = S.set.browse; if (!b) return;
  b.loading = true; b.error = ''; render();
  try {
    const r = await api('/api/browse?path=' + encodeURIComponent(path || ''));
    Object.assign(b, { path: r.path, parent: r.parent, dirs: r.dirs, truncated: r.truncated, loading: false });
  } catch (_) {
    if (fallback && path) return browseTo('', false);      // typed path unusable -> start at the drives / home folder
    b.loading = false; b.error = 'This folder cannot be opened.';
  }
  if (S.set.browse === b) render();
}
async function saveSettings(reset) {
  const T = S.set; if (T.busy) return;
  T.busy = true; T.msg = null; render();
  try {
    const r = reset ? await postJson('/api/settings/reset', {}) : await postJson('/api/settings', Object.fromEntries(SRC.map(([k]) => [k, T.form[k] || ''])));
    if (!r.ok) throw userError(await errorOf(r));
    T.data = await r.json(); T.form = { ...T.data.values };
    T.msg = { type: 'ok', text: reset ? 'Defaults restored.' : 'Saved – the new folders are being watched.' };
    S.rel.data = null; S.rel.sel.clear(); S.rel.preview = null; S.rel.id = '';
    await poll();
  } catch (e) { T.msg = { type: 'err', text: e.user ? e.message : 'The settings could not be saved.' }; }
  T.busy = false; render();
}

// ------------------------------------------------------------------ events for the new views
function relCommand(ev, el) {
  const a = el.dataset.act;
  switch (a) {
    case 'rel-retry': S.rel.error = ''; loadRelease(); return true;
    case 'rel-filter': S.f.rel.status = el.dataset.status; setTab('release'); return true;
    case 'rel-area': closeItem(); S.f.rel = { q: '', status: '', area: el.dataset.name, kind: '', plat: '' }; if (S.tab !== 'release') setTab('release'); else render(); { const t = $('#rel-items'); if (t) t.scrollIntoView({ block: 'start' }); } return true;
    case 'rel-selarea': { const ar = S.rel.data && S.rel.data.areas.find((x) => x.name === el.dataset.name); if (ar) { ar.gapItems.forEach((u) => S.rel.sel.add(u)); S.rel.preview = null; S.rel.msg = null; fillResults(); paintPanel(); const p = $('#relpanel'); if (p) p.scrollIntoView({ block: 'center' }); } return true; }
    case 'rel-sel': relSelect(el.dataset.kind); return true;
    case 'rel-preview': relGenerate(true); return true;
    case 'rel-create': relGenerate(false); return true;
    case 'rel-item': openItem(el.dataset.uid); return true;
    case 'item-close': closeItem(); return true;
    case 'item-toggle': { const d = S.itemDrawer; if (d) { S.rel.sel.has(d.uid) ? S.rel.sel.delete(d.uid) : S.rel.sel.add(d.uid); S.rel.preview = null; paintItemDrawer(); fillResults(); paintPanel(); } return true; }
    case 'item-case': loadCase(el.dataset.id); return true;
    case 'set-retry': S.set.error = ''; loadSettings(false); return true;
    case 'set-save': saveSettings(false); return true;
    case 'set-undo': S.set.form = { ...S.set.data.values }; S.set.msg = null; render(); return true;
    case 'set-reset': saveSettings(true); return true;
    case 'set-browse': S.set.browse = { target: el.dataset.key, path: '', dirs: [], loading: true, error: '' }; browseTo(S.set.form[el.dataset.key] || '', true); return true;
    case 'set-browse-go': browseTo(el.dataset.path); return true;
    case 'set-browse-close': S.set.browse = null; render(); return true;
    case 'set-browse-pick': { const b = S.set.browse; if (b && b.path) { S.set.form[b.target] = b.path; S.set.browse = null; render(); } return true; }
    default: return false;
  }
}
document.addEventListener('click', (ev) => {
  if (ev.target.closest('input[type="checkbox"], td.cb, th.cb')) return;   // checkboxes are handled by the change listener
  const el = ev.target.closest('[data-act]');
  if (!el || el.disabled) return;
  if (relCommand(ev, el)) ev.preventDefault();
}, true);
document.addEventListener('change', (ev) => {
  const t = ev.target;
  if (t.dataset.sel) {
    t.checked ? S.rel.sel.add(t.dataset.sel) : S.rel.sel.delete(t.dataset.sel);
    const tr = t.closest('tr'); if (tr) tr.classList.toggle('sel', t.checked);
    relSelChanged();
  } else if (t.dataset.selAll) {
    const shown = relItems().filter((i) => i.status !== 'technical').slice(0, MAX_ROWS);
    shown.forEach((i) => (t.checked ? S.rel.sel.add(i.uid) : S.rel.sel.delete(i.uid)));
    S.rel.preview = null; S.rel.msg = null; fillResults(); paintPanel();
  } else if (t.dataset.relsel) {
    S.rel.id = t.value; S.rel.data = null; S.rel.sel.clear(); S.rel.preview = null; S.rel.msg = null; S.rel.error = '';
    render();
  } else if (t.dataset.gen) {
    if (t.dataset.gen === 'fmt') S.rel.fmt = t.value === 'docx' ? 'docx' : 'csv';
    else S.rel.save = t.checked;
    S.rel.preview = null; S.rel.msg = null; paintPanel();
  }
}, true);
document.addEventListener('input', (ev) => {
  const t = ev.target;
  if (t.dataset && t.dataset.set) {
    S.set.form[t.dataset.set] = t.value; S.set.msg = null;
    const d = S.set.data;
    const dirty = !!d && SRC.some(([k]) => (S.set.form[k] || '') !== (d.values[k] || ''));
    document.querySelectorAll('[data-act="set-save"],[data-act="set-undo"]').forEach((b) => { b.disabled = !dirty || S.set.busy; });
    const m = $('.set-msg'); if (m) m.remove();
  }
}, true);
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') {
    if (S.drawer) return;                                          // a test drawer on top closes first
    if (S.itemDrawer) { ev.stopImmediatePropagation(); closeItem(); }
    else if (S.set.browse && S.tab === 'settings') { S.set.browse = null; render(); }
  }
}, true);
