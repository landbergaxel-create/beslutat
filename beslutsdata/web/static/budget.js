/* Budget-sidan (/budget). Ingen byggprocess: vanlig JavaScript.
   Hämtar data från /api/budget/... (beslutsdata/budget/api.py).
   Adresser inom sidan: #kommuner, #regioner, #staten och #enhet-0180. */
{
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const main = $('#budget-innehall');
const NOW = new Date().getFullYear();
const YEARS = Array.from({ length: 12 }, (_, i) => String(NOW - 12 + i)); // stigande, t.o.m. förra året
const LEVELS = {
  kommuner: { label: 'Kommuner', type: 'K', one: 'Kommun' },
  regioner: { label: 'Regioner', type: 'L', one: 'Region' },
  staten: { label: 'Staten' },
};
const MAX_COLS = 8, MAX_CMP = 5;
const META = new Map(); // nyckeltals-id -> {title, short, ...}

// ---------- Tillstånd (sparas i webbläsaren som bekvämlighet) ----------
const st = { level: 'kommuner', year: YEARS[YEARS.length - 1], cols: {}, sort: {}, filter: '', cmp: { K: [], L: [] }, sb: { year: null, typ: 'budget', key: 'belopp_mkr', dir: -1 } };
try { Object.assign(st, JSON.parse(localStorage.getItem('beslutat-budget') || '{}'), { filter: '' }); } catch (e) { /* ingen lagring */ }
if (!YEARS.includes(st.year)) st.year = YEARS[YEARS.length - 1];
const save = () => { try { localStorage.setItem('beslutat-budget', JSON.stringify(st)); } catch (e) { /* ignorera */ } };

// ---------- API ----------
const memo = new Map();
async function api(path) {
  if (memo.has(path)) return memo.get(path);
  const r = await fetch(path);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  const j = await r.json();
  memo.set(path, j);
  return j;
}
const remember = list => list.forEach(k => META.set(k.id, { ...(META.get(k.id) || {}), ...k }));

// ---------- Formatering ----------
const kind = id => { const t = (META.get(id)?.title || '').toLowerCase(); return /\(%\)|andel|%/.test(t) ? '%' : t.includes('kr/inv') ? 'kr' : ''; };
const nf = d => new Intl.NumberFormat('sv-SE', { maximumFractionDigits: d });
function fmt(v, id) {
  if (v == null) return '–';
  const k = kind(id), d = k === '%' || Math.abs(v) < 100 ? 2 : 0;
  return nf(d).format(v) + (k === '%' ? ' %' : k === 'kr' ? ' kr' : '');
}
function change(cur, prev, id) {
  if (cur == null || prev == null) return '';
  let txt, diff;
  if (kind(id) === '%') { diff = cur - prev; txt = `${diff > 0 ? '+' : ''}${nf(2).format(diff)} p.e.`; }
  else { if (!prev) return ''; diff = (cur - prev) / Math.abs(prev) * 100; txt = `${diff > 0 ? '+' : ''}${nf(1).format(diff)} %`; }
  return `<span class="chg ${diff > 0 ? 'up' : diff < 0 ? 'down' : ''}">${esc(txt)}</span>`;
}
const label = id => META.get(id)?.short || META.get(id)?.title || id;
const prevYear = y => YEARS.includes(String(+y - 1)) ? String(+y - 1) : null;

// ---------- Navigering ----------
function route() {
  // Gamla adresser från den fristående versionen (#budget-kommuner) fungerar också.
  const h = location.hash.slice(1).replace(/^budget-/, '') || st.level;
  const show = p => p.catch(e => { main.innerHTML = `<div class="wrap empty"><h2>Något gick fel</h2><p>${esc(e.message)}</p><p class="muted">Kunde inte hämta siffror från Kolada. Försök igen om en stund.</p></div>`; });
  if (h.startsWith('enhet-')) return show(renderUnit(h.slice(6)));
  if (LEVELS[h]) st.level = h;
  show(renderBudget());
}
window.addEventListener('hashchange', () => { route(); window.scrollTo(0, 0); });

// ---------- Budget ----------
let view = null; // {type, units, riket, d}
async function renderBudget() {
  save();
  const tabs = Object.entries(LEVELS).map(([k, v]) => `<a href="#${k}" ${st.level === k ? 'aria-current="page"' : ''}>${v.label}</a>`).join('');
  main.innerHTML = `<div class="wrap"><h1>Budget och nyckeltal</h1>
    <p class="lede">Ekonomi och verksamhet för stat, regioner och kommuner. Sortera, filtrera och jämför – klicka på ett namn för hela profilen.</p>
    <nav class="tabs" aria-label="Nivå">${tabs}</nav><div id="area"><p class="muted">Hämtar data…</p></div></div>`;
  if (st.level === 'staten') return renderStaten($('#area'));
  const type = LEVELS[st.level].type;
  const [u, cur] = await Promise.all([api(`/api/budget/units?type=${type}`), api(`/api/budget/curated?type=${type}`)]);
  remember(cur);
  for (const id of (st.cols[type] || []).filter(id => !META.has(id))) remember(await api(`/api/budget/kpis?type=${type}&q=${id}`).catch(() => []));
  if (!st.cols[type]?.length) st.cols[type] = cur.filter(c => c.default).map(c => c.id);
  st.sort[type] ||= { id: st.cols[type][0], dir: -1 };
  view = { type, units: u.units, riket: u.riket, cur, d: {} };
  $('#area').innerHTML = `
    <div class="controls">
      <label>År<select id="year">${YEARS.slice().reverse().map(y => `<option ${y === st.year ? 'selected' : ''}>${y}</option>`).join('')}</select></label>
      <label>Filtrera<input id="filter" type="search" placeholder="Namn på ${LEVELS[st.level].one.toLowerCase()}" value="${esc(st.filter)}"></label>
      <button class="btn" id="addk" type="button" aria-expanded="false">+ Lägg till nyckeltal</button>
    </div>
    <div id="picker" class="picker" hidden><label class="sr" for="kq">Sök nyckeltal</label><input id="kq" type="search" placeholder="Sök bland Koladas nyckeltal, t.ex. grundskola kostnad" style="width:100%"><div class="list" id="klist"></div></div>
    <div id="chips" class="chips"></div><div class="scroll" id="tbl"><p class="muted">Hämtar data…</p></div><div id="cmp"></div>`;
  drawChips();
  await loadData();
}
async function loadData() {
  const { type } = view, yrs = [prevYear(st.year), st.year].filter(Boolean);
  view.d = await api(`/api/budget/data?type=${type}&kpis=${st.cols[type].join(',')}&years=${yrs.join(',')}`);
  drawTable();
  await drawCompare();
}
function drawChips() {
  const { type, cur } = view, cols = st.cols[type];
  const sug = cur.filter(c => !cols.includes(c.id)).slice(0, 6);
  $('#chips').innerHTML = cols.map(id => `<span class="chip" title="${esc(META.get(id)?.title)}">${esc(label(id))}<button type="button" data-rm="${esc(id)}" aria-label="Ta bort ${esc(label(id))}">×</button></span>`).join('')
    + sug.map(c => `<button type="button" class="chip sug" data-add="${esc(c.id)}" title="${esc(c.title)}">+ ${esc(label(c.id))}</button>`).join('');
}
function rows() {
  const { type, units, d } = view, s = st.sort[type], f = st.filter.trim().toLowerCase();
  const v = (unit, id, y = st.year) => d[id]?.[unit]?.[y] ?? null;
  let r = units.filter(x => !f || x.title.toLowerCase().includes(f)).map(x => ({ ...x, v }));
  if (s.id === 'name') r.sort((a, b) => a.title.localeCompare(b.title, 'sv') * s.dir);
  else r.sort((a, b) => { const A = v(a.id, s.id), B = v(b.id, s.id); return A == null ? 1 : B == null ? -1 : (A - B) * s.dir; });
  return r;
}
function drawTable() {
  const { type, riket, d, units } = view, cols = st.cols[type], s = st.sort[type], py = prevYear(st.year), picked = st.cmp[type];
  const cell = (unit, id) => { const c = d[id]?.[unit]?.[st.year] ?? null; return `<td>${fmt(c, id)}${py ? change(c, d[id]?.[unit]?.[py] ?? null, id) : ''}</td>`; };
  const ariaS = id => s.id === id ? `aria-sort="${s.dir < 0 ? 'descending' : 'ascending'}"` : '';
  const r = rows();
  const riketRow = riket && cols.some(id => d[id]?.['0000']?.[st.year] != null)
    ? `<tr class="riket"><td class="pick"></td><td class="name">Riket <span class="muted">(hela landet)</span></td>${cols.map(id => cell('0000', id)).join('')}</tr>` : '';
  $('#tbl').innerHTML = `<table><thead><tr><th class="pick"><span class="sr">Jämför</span></th>
    <th class="name" ${ariaS('name')}><button type="button" data-sort="name">${LEVELS[st.level].one}</button></th>
    ${cols.map(id => `<th ${ariaS(id)} title="${esc(META.get(id)?.title)}"><button type="button" data-sort="${esc(id)}">${esc(label(id))}</button></th>`).join('')}</tr></thead>
    <tbody>${riketRow}${r.map(x => `<tr><td class="pick"><input type="checkbox" data-cmp="${esc(x.id)}" aria-label="Jämför ${esc(x.title)}" ${picked.includes(x.id) ? 'checked' : ''}></td>
      <td class="name"><a href="#enhet-${esc(x.id)}">${esc(x.title)}</a></td>${cols.map(id => cell(x.id, id)).join('')}</tr>`).join('')}</tbody></table>
    <p class="count">${r.length} av ${units.length} ${LEVELS[st.level].label.toLowerCase()} · ${st.year}${py ? ` · förändring mot ${py}` : ''} · Källa: Kolada</p>`;
}
async function drawCompare() {
  const { type, units, cur } = view, picked = st.cmp[type], box = $('#cmp');
  if (!picked.length) { box.innerHTML = `<p class="muted" style="margin-top:20px">Bocka i upp till ${MAX_CMP} rader för att jämföra dem sida vid sida.</p>`; return; }
  const ids = [...new Set([...st.cols[type], ...cur.map(c => c.id)])].slice(0, 40);
  const d = await api(`/api/budget/data?type=${type}&kpis=${ids.join(',')}&years=${st.year}`);
  remember(cur);
  const who = [...picked.map(id => units.find(u => u.id === id)).filter(Boolean), { id: '0000', title: 'Riket' }];
  const body = ids.filter(id => who.some(w => d[id]?.[w.id]?.[st.year] != null)).map(id => {
    const vals = who.map(w => d[id]?.[w.id]?.[st.year] ?? null), mx = Math.max(...vals.map(v => Math.abs(v ?? 0))) || 1;
    return `<tr><td class="name">${esc(META.get(id)?.title || id)}</td>${vals.map(v => `<td>${fmt(v, id)}${v == null ? '' : `<div class="track"><div class="bar ${v < 0 ? 'neg' : ''}" style="width:${Math.round(Math.abs(v) / mx * 100)}%"></div></div>`}</td>`).join('')}</tr>`;
  }).join('');
  box.innerHTML = `<section class="cmp"><div class="controls" style="justify-content:space-between"><h2>Jämförelse ${st.year}</h2><button class="btn" type="button" id="clr">Rensa jämförelse</button></div>
    <div class="scroll"><table><thead><tr><th class="name">Nyckeltal</th>${who.map(w => `<th>${w.id === '0000' ? 'Riket' : `<a href="#enhet-${esc(w.id)}">${esc(w.title)}</a>`}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div></section>`;
}

// ---------- Staten (statsbudget från CSV) ----------
async function renderStaten(area) {
  const all = await api('/api/budget/statsbudget');
  if (!all.length) {
    area.innerHTML = `<div class="empty"><h2>Statsbudgeten är inte inlagd än</h2>
      <p>Statsbudgeten hämtas inte från ett API. Lägg in den i filen <code>beslutsdata/budget/statsbudget.csv</code>, en rad per utgiftsområde och år, så visas den här direkt.</p>
      <pre>ar;utgiftsomrade_nr;utgiftsomrade;typ;belopp_mkr;kalla</pre>
      <p class="muted">typ är <code>budget</code> eller <code>utfall</code>. belopp_mkr i miljoner kronor, till exempel 12 345,6. kalla kan vara t.ex. budgetpropositionen eller ESV.</p></div>`;
    return;
  }
  const years = [...new Set(all.map(r => r.ar))].sort(), typs = [...new Set(all.map(r => r.typ))];
  if (!years.includes(st.sb.year)) st.sb.year = years[years.length - 1];
  if (!typs.includes(st.sb.typ)) st.sb.typ = typs[0];
  const draw = () => {
    const sel = all.filter(r => r.ar === st.sb.year && r.typ === st.sb.typ), py = String(+st.sb.year - 1);
    const prev = Object.fromEntries(all.filter(r => r.ar === py && r.typ === st.sb.typ).map(r => [r.nr || r.namn, r.belopp_mkr]));
    const tot = sel.reduce((a, r) => a + r.belopp_mkr, 0), k = st.sb.key;
    sel.sort((a, b) => (typeof a[k] === 'string' ? a[k].localeCompare(b[k], 'sv', { numeric: true }) : a[k] - b[k]) * st.sb.dir);
    const th = (key, txt) => `<th ${st.sb.key === key ? `aria-sort="${st.sb.dir < 0 ? 'descending' : 'ascending'}"` : ''}><button type="button" data-sb="${key}">${txt}</button></th>`;
    $('#sbt').innerHTML = `<table><thead><tr>${th('nr', 'UO')}${th('namn', 'Utgiftsområde')}${th('belopp_mkr', 'Miljoner kr')}<th>Mot ${py}</th><th>Andel</th></tr></thead><tbody>
      ${sel.map(r => { const p = prev[r.nr || r.namn]; const ch = p ? (r.belopp_mkr - p) / Math.abs(p) * 100 : null;
        return `<tr><td>${esc(r.nr)}</td><td style="text-align:left;white-space:normal">${esc(r.namn)}</td><td>${nf(1).format(r.belopp_mkr)}</td>
        <td>${ch == null ? '–' : `<span class="${ch > 0 ? 'up' : ch < 0 ? 'down' : ''}">${ch > 0 ? '+' : ''}${nf(1).format(ch)} %</span>`}</td><td>${nf(1).format(r.belopp_mkr / tot * 100)} %</td></tr>`; }).join('')}
      <tr class="riket"><td></td><td style="text-align:left">Totalt</td><td>${nf(1).format(tot)}</td><td></td><td>100 %</td></tr></tbody></table>
      <p class="count">${sel.length} utgiftsområden · ${esc(st.sb.typ)} ${esc(st.sb.year)}</p>`;
  };
  area.innerHTML = `<div class="controls">
    <label>År<select id="sby">${years.slice().reverse().map(y => `<option ${y === st.sb.year ? 'selected' : ''}>${esc(y)}</option>`).join('')}</select></label>
    <label>Visa<select id="sbtyp">${typs.map(t => `<option ${t === st.sb.typ ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label></div>
    <div class="scroll" id="sbt"></div>`;
  area.onchange = e => { if (e.target.id === 'sby') st.sb.year = e.target.value; if (e.target.id === 'sbtyp') st.sb.typ = e.target.value; save(); draw(); };
  area.onclick = e => { const b = e.target.closest('[data-sb]'); if (!b) return; st.sb.dir = st.sb.key === b.dataset.sb ? -st.sb.dir : -1; st.sb.key = b.dataset.sb; draw(); };
  draw();
}

// ---------- Profil för kommun eller region ----------
function spark(series) {
  const pts = series.filter(p => p[1] != null);
  if (pts.length < 2) return '';
  const W = 140, H = 34, vs = pts.map(p => p[1]), lo = Math.min(...vs), hi = Math.max(...vs), span = hi - lo || 1;
  const xy = pts.map(([, v], i) => `${(i / (pts.length - 1) * W).toFixed(1)},${(H - (v - lo) / span * H).toFixed(1)}`);
  const last = xy[xy.length - 1].split(',');
  return `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" aria-hidden="true"><polyline points="${xy.join(' ')}" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="${last[0]}" cy="${last[1]}" r="3.2" fill="var(--red)"/></svg>`;
}
async function renderUnit(id) {
  main.innerHTML = '<div class="wrap"><p class="muted">Hämtar profil…</p></div>';
  const res = await api(`/api/budget/unit/${encodeURIComponent(id)}?years=${YEARS.slice(-6).join(',')}`);
  const u = res.unit, t = u.type === 'L' ? 'L' : 'K', lv = t === 'L' ? 'regioner' : 'kommuner';
  const cur = await api(`/api/budget/curated?type=${t}`);
  remember(cur);
  const yrs = res.years, d = res.data;
  const series = kid => yrs.map(y => [y, d[kid]?.[id]?.[y] ?? null]);
  const latest = kid => { const s = series(kid).filter(p => p[1] != null); return s[s.length - 1] || null; };
  const pop = latest('N01951');
  const cards = cur.map(c => {
    const l = latest(c.id); if (!l) return '';
    const prev = d[c.id]?.[id]?.[String(+l[0] - 1)] ?? null, rk = d[c.id]?.['0000']?.[l[0]] ?? null;
    return `<article class="card"><h3 title="${esc(c.description)}">${esc(c.title)}</h3><div class="v">${fmt(l[1], c.id)}</div>
      <div class="meta"><span>${esc(l[0])} ${change(l[1], prev, c.id).replace('class="chg', 'class="')}</span>${rk != null ? `<span>Riket ${fmt(rk, c.id)}</span>` : ''}</div>${spark(series(c.id))}</article>`;
  }).join('');
  const inCmp = st.cmp[t].includes(id);
  main.innerHTML = `<div class="wrap"><div class="crumb"><a href="#${lv}">Budget</a> › <a href="#${lv}">${LEVELS[lv].label}</a> › ${esc(u.title)}</div>
    <div class="hero"><div><h1>${esc(u.title)}</h1><p class="lede" style="margin:0">${LEVELS[lv].one} · Kolada-kod ${esc(u.id)}</p>
      <p style="margin-top:16px"><button class="btn ${inCmp ? '' : 'dark'}" type="button" id="tocmp">${inCmp ? 'Ta bort ur jämförelsen' : 'Lägg till i jämförelse'}</button></p></div>
      ${pop ? `<div class="big">${nf(0).format(pop[1])}<small>invånare ${esc(pop[0])}</small></div>` : ''}</div>
    <h2>Ekonomi i korthet</h2>${cards ? `<div class="cards">${cards}</div>` : '<p class="muted">Inga nyckeltal hittades för den här enheten.</p>'}
    <p class="count">Senaste tillgängliga år per nyckeltal. Förändring mot året innan. Källa: Kolada.</p></div>`;
  $('#tocmp').onclick = () => {
    const a = st.cmp[t];
    if (a.includes(id)) a.splice(a.indexOf(id), 1); else { if (a.length >= MAX_CMP) a.shift(); a.push(id); }
    st.level = lv; save(); location.hash = lv;
  };
}

// ---------- Händelser ----------
let tKpi;
main.addEventListener('click', e => {
  const t = e.target.closest('button, [data-sort]');
  if (!t || !view) return;
  const type = view.type;
  if (t.dataset.sort) { const s = st.sort[type]; s.dir = s.id === t.dataset.sort ? -s.dir : (t.dataset.sort === 'name' ? 1 : -1); s.id = t.dataset.sort; save(); drawTable(); }
  else if (t.dataset.rm) { st.cols[type] = st.cols[type].filter(x => x !== t.dataset.rm); if (st.sort[type].id === t.dataset.rm) st.sort[type].id = 'name'; save(); drawChips(); loadData().catch(err => alertBox(err)); }
  else if (t.dataset.add) { addCol(t.dataset.add); }
  else if (t.id === 'addk') { const p = $('#picker'); p.hidden = !p.hidden; t.setAttribute('aria-expanded', String(!p.hidden)); if (!p.hidden) { $('#kq').focus(); searchKpi(''); } }
  else if (t.id === 'clr') { st.cmp[type] = []; save(); drawTable(); drawCompare(); }
});
main.addEventListener('change', e => {
  if (!view) return;
  if (e.target.id === 'year') { st.year = e.target.value; save(); loadData().catch(alertBox); }
  if (e.target.dataset.cmp) {
    const a = st.cmp[view.type], id = e.target.dataset.cmp;
    if (e.target.checked) { if (a.length >= MAX_CMP) a.shift(); a.push(id); } else a.splice(a.indexOf(id), 1);
    save(); drawTable(); drawCompare().catch(alertBox);
  }
});
main.addEventListener('input', e => {
  if (e.target.id === 'filter') { st.filter = e.target.value; drawTable(); }
  if (e.target.id === 'kq') { clearTimeout(tKpi); tKpi = setTimeout(() => searchKpi(e.target.value), 250); }
});
function addCol(id) {
  const type = view.type, cols = st.cols[type];
  if (!cols.includes(id)) { if (cols.length >= MAX_COLS) cols.shift(); cols.push(id); }
  st.sort[type].id = id; st.sort[type].dir = -1; save(); drawChips();
  $('#picker').hidden = true;
  loadData().catch(alertBox);
}
async function searchKpi(q) {
  const list = await api(`/api/budget/kpis?type=${view.type}&q=${encodeURIComponent(q)}`);
  remember(list);
  const box = $('#klist');
  box.innerHTML = list.length ? list.map(k => `<button type="button" data-pick="${esc(k.id)}">${esc(k.title)}<small>${esc(k.operating_area || '')} · ${esc(k.id)}</small></button>`).join('') : '<p class="muted" style="padding:10px 12px;margin:0">Inga nyckeltal matchade.</p>';
  box.onclick = e => { const b = e.target.closest('[data-pick]'); if (b) addCol(b.dataset.pick); };
}
function alertBox(err) { const t = $('#tbl'); if (t) t.innerHTML = `<p class="down">Kunde inte hämta data: ${esc(err.message)}</p>`; }

// Sökrutan i menyn: alla kommuner och regioner
const qi = $('#bq'), qres = $('#bqres');
let allUnits = null;
qi.addEventListener('input', async () => {
  const s = qi.value.trim().toLowerCase();
  if (!s) { qres.hidden = true; return; }
  allUnits ||= await Promise.all(['K', 'L'].map(t => api(`/api/budget/units?type=${t}`))).then(r => r.flatMap(x => x.units)).catch(() => []);
  const hits = allUnits.filter(u => u.title.toLowerCase().includes(s)).slice(0, 8);
  qres.innerHTML = hits.length ? hits.map(u => `<button type="button" data-go="${esc(u.id)}">${esc(u.title)}<span class="muted">${u.type === 'L' ? 'Region' : 'Kommun'}</span></button>`).join('') : '<p class="muted" style="padding:10px 12px;margin:0">Ingen träff</p>';
  qres.hidden = false;
});
qres.addEventListener('click', e => { const b = e.target.closest('[data-go]'); if (!b) return; qres.hidden = true; qi.value = ''; location.hash = `enhet-${b.dataset.go}`; });
qi.addEventListener('keydown', e => { if (e.key === 'Enter') { const b = qres.querySelector('[data-go]'); if (b) b.click(); } if (e.key === 'Escape') qres.hidden = true; });
document.addEventListener('click', e => { if (!e.target.closest('.search')) qres.hidden = true; });

route();
}
