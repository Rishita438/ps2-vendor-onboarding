const feed = document.getElementById('feed');
const names = Object.fromEntries(STAGE_NAMES.map(s => [s[0], s[1]]));
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const groups = {};
let t0 = null, timer = null, finished = false;

function group(stage) {
  if (!groups[stage]) {
    const g = document.createElement('div');
    g.className = 'grp';
    g.innerHTML = `<div class="grp-h">${esc(names[stage] || stage)}</div><div class="body"></div>`;
    feed.appendChild(g);
    groups[stage] = g.querySelector('.body');
  }
  return groups[stage];
}
function railEl(stage) { return document.querySelector(`.stage[data-stage="${stage}"]`); }

function evidence(ev) {
  if (!ev || !ev.length) return '';
  const hasDoc = ev.some(e => e.doc !== undefined), hasForm = ev.some(e => e.form !== undefined);
  return `<div class="ev"><table><thead><tr><th></th>${hasForm ? '<th>Submitted / reference</th>' : ''}${hasDoc ? '<th>Found in documents / records</th>' : ''}</tr></thead><tbody>` +
    ev.map(e => `<tr><td class="faint">${esc(e.label)}</td>${hasForm ? `<td class="mono">${esc(e.form ?? '')}</td>` : ''}${hasDoc ? `<td class="mono">${esc(e.doc ?? '')}</td>` : ''}</tr>`).join('') +
    '</tbody></table></div>';
}
const ICON = { pass: '✓', fail: '!', warn: 'i', skip: '–' };

function renderCheck(c) {
  const el = document.createElement('div');
  el.className = `chk ${c.status} ${c.severity || ''}`;
  const showEv = c.status !== 'pass' || (c.evidence || []).length && ['X1', 'X3', 'R1'].includes(c.id) || c.id === 'X4' && /normalis/.test(c.detail);
  el.innerHTML = `<div class="i">${ICON[c.status]}</div><div class="id">${esc(c.id)}</div>
    <div><div class="nm">${esc(c.name)}</div><div class="dt">${esc(c.detail)}</div>
      ${showEv ? evidence(c.evidence) : ''}
      ${c.status === 'fail' && c.fix ? `<div class="fixline">Ask the vendor: ${esc(c.fix)}</div>` : ''}
      ${c.status === 'fail' && c.review_q ? `<div class="revline">Reviewer question: ${esc(c.review_q)}</div>` : ''}</div>
    <div>${c.severity && c.status !== 'pass' && c.status !== 'skip' ? `<span class="sev sev-${c.severity}">${c.severity}</span>` : ''}</div>`;
  return el;
}

function renderDoc(d) {
  const keys = ['legal_name', 'gstin', 'pan', 'cin', 'account_holder', 'account_number', 'ifsc', 'bank_name', 'state', 'valid_from', 'valid_to'];
  const kv = keys.filter(k => d[k]).map(k => `<div><span>${k.replace(/_/g, ' ')}</span><span class="mono">${esc(d[k])}</span></div>`).join('');
  const el = document.createElement('div');
  el.className = 'doc';
  const right = d.doc_type === d.slot;
  el.innerHTML = `<div class="row between"><div><b>${esc(d.slot.replace(/_/g, ' '))}</b> <span class="faint small">· ${esc(d.file)}</span></div>
     <div class="row small"><span class="pill" style="${right ? '' : 'color:var(--warn);border-color:#f5dfb8'}">read as: ${esc(d.doc_type.replace(/_/g, ' '))}</span>
     <span class="faint">${esc(d.engine)}${d.model ? ' · ' + esc(d.model) : ''} · conf ${esc(d.confidence)} · ${esc(d.seconds)}s</span>
     <a class="small" href="/files/${RUN_ID}/${esc(d.slot)}" target="_blank">view file</a></div></div>
     <div class="faint small">${esc(d.summary || '')}${d.engine_note ? ' · ' + esc(d.engine_note) : ''}</div>${kv ? `<div class="kv">${kv}</div>` : ''}`;
  return el;
}

function mail(m, title) {
  return `<div class="mail mt"><div class="hd"><div><b>${esc(title)}</b></div><div><span>To</span>${esc(m.to)}</div><div><span>Subject</span>${esc(m.subject)}</div></div><pre>${esc(m.body)}</pre></div>`;
}

function renderDecision(d) {
  const box = document.getElementById('decision');
  const c = d.counts;
  box.innerHTML = `<div class="card decision ${d.status} mb">
    <div class="row between"><div><div class="faint small">Decision</div><div class="big">${esc(d.status)}${d.status === 'pending' ? ` <span style="font-size:15px;font-weight:600">· ${d.sub_status === 'awaiting_vendor' ? 'awaiting vendor' : 'internal review'}</span>` : ''}</div></div>
    <div style="text-align:right"><div class="faint small">Next step owner</div><b>${esc(d.owner)}</b></div></div>
    <div class="mt">${esc(d.headline)}</div>
    <div class="faint small" style="margin-top:4px">Rule applied: ${esc(d.rule)}</div>
    <div class="counts"><span class="pill" style="color:var(--ok)">${c.pass} passed</span>
      ${c.critical ? `<span class="sev sev-critical">${c.critical} critical</span>` : ''}${c.fixable ? `<span class="sev sev-fixable">${c.fixable} fixable</span>` : ''}
      ${c.review ? `<span class="sev sev-review">${c.review} review</span>` : ''}${c.warning ? `<span class="sev sev-warning">${c.warning} warning</span>` : ''}
      ${c.skip ? `<span class="pill">${c.skip} skipped</span>` : ''}</div>
    <div id="msgs"></div></div>`;
  const live = document.getElementById('live');
  live.className = `status st-${d.status}`; live.textContent = d.status;
}

const es = new EventSource(`/api/runs/${RUN_ID}/stream`);
es.addEventListener('stage_start', e => {
  const d = JSON.parse(e.data);
  if (!t0) { t0 = d.ts; timer = setInterval(() => { if (!finished) document.getElementById('clock').textContent = ((Date.now() / 1000) - t0).toFixed(1) + ' s'; }, 100); }
  document.querySelectorAll('.stage.active').forEach(s => s.classList.remove('active'));
  railEl(d.stage)?.classList.add('active');
  if (!['decision', 'communicate'].includes(d.stage)) group(d.stage);
});
es.addEventListener('stage_end', e => {
  const d = JSON.parse(e.data), el = railEl(d.stage);
  if (!el) return;
  el.classList.remove('active');
  el.classList.add(d.fails ? 'issue' : 'ok');
  el.querySelector('.ic span').textContent = d.fails ? '!' : '✓';
  if (d.n) el.querySelector('.cnt').textContent = d.fails ? `${d.fails}/${d.n} issues` : `${d.n} ok`;
});
es.addEventListener('log', e => {
  const d = JSON.parse(e.data), l = document.createElement('div');
  l.className = 'log'; l.textContent = d.text;
  (['intake'].includes(d.stage) ? group(d.stage) : (document.getElementById('msgs') || group(d.stage))).appendChild(l);
});
es.addEventListener('doc_start', e => {
  const d = JSON.parse(e.data), el = document.createElement('div');
  el.className = 'reading'; el.id = 'reading-' + d.slot;
  el.innerHTML = `<div class="spin"></div>Reading ${esc(d.label)} with ${d.engine === 'gemini' ? 'Gemini' : d.engine === 'claude' ? 'Claude' : 'the offline parser'}…`;
  group('documents').appendChild(el);
});
es.addEventListener('doc', e => {
  const d = JSON.parse(e.data);
  document.getElementById('reading-' + d.slot)?.remove();
  group('documents').appendChild(renderDoc(d));
});
es.addEventListener('check', e => { const c = JSON.parse(e.data); group(c.stage).appendChild(renderCheck(c)); });
es.addEventListener('decision', e => renderDecision(JSON.parse(e.data)));
es.addEventListener('message', e => {
  const d = JSON.parse(e.data), m = document.getElementById('msgs');
  m.insertAdjacentHTML('beforeend', mail(d.email, 'Drafted message to vendor') + (d.internal ? mail(d.internal, 'Internal note') : ''));
});
es.addEventListener('done', () => {
  finished = true; es.close();
  document.querySelectorAll('.stage').forEach(s => s.classList.remove('active'));
  const c = railEl('communicate'); c.classList.add('ok'); c.querySelector('.ic span').textContent = '✓';
  window.scrollTo({ top: 0, behavior: 'smooth' });
});
es.addEventListener('error', e => {
  if (!e.data) return;  // transport errors carry no data; EventSource reconnects by itself
  finished = true; es.close();
  const d = JSON.parse(e.data);
  document.getElementById('decision').innerHTML = `<div class="card decision rejected mb"><div class="big">Run failed</div><div class="mono small mt">${esc(d.text)}</div></div>`;
  const live = document.getElementById('live'); live.className = 'status st-error'; live.textContent = 'error';
});
