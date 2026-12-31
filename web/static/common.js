/* Shared helpers of all pages (system and application).
   Colours only through CSS variables, texts through t() (i18n.js, dictionaries lang/de.js + lang/de-app.js).
   Included in <head> (head.html), so it is available to every page:
     getJSON(url), postJSON(url, body)   requests; on 401 to the login and then back
     mt(label, value, unit, cls)         Tile with a key figure (in <div class="mtgrid">)
     kv(label, value)                    Zeile Bezeichnung / Wert
     trendChart(id, series, every, span) line chart on a <canvas>
     age(ts)                             "5 min ago"
     links(text)                         escaped text whose web addresses can be clicked
     openView(el), closeView(el, f)      .split of mesh.css: opened on the phone, "back" of the phone closes it again
     headerLoop()                        header every 5 s from /api/status (pages without a request of their own)
   From head.html: $(id), esc(s), fx(v, d, u), fmt(v, d), badge(el, text, kind), pill(text, kind), msg(text). */

async function getJSON(url) {
  const r = await fetch(url, {cache: 'no-store'});
  if (r.status === 401) { location.href = '/login?next=' + encodeURIComponent(location.pathname); throw new Error('login'); }
  if (!r.ok) throw new Error(r.status);
  return r.json();
}
async function postJSON(url, body) {
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  let d = {};
  try { d = await r.json(); } catch (e) { }
  if (r.status === 401) { location.href = '/login?next=' + encodeURIComponent(location.pathname); }
  return {ok: r.ok && d.ok !== false, data: d};
}

// Tile with a key figure
function mt(label, value, unit, cls) {
  return '<div class="mt' + (cls ? ' ' + cls : '') + '"><div class="l">' + esc(t(label)) + '</div><div class="v">' + value +
    (unit ? ' <small>' + esc(unit) + '</small>' : '') + '</div></div>';
}
function kv(label, value) { return '<div class="kv"><span>' + esc(t(label)) + '</span><span>' + value + '</span></div>'; }

// ---- Chart: evenly sampled series ----
function prepCanvas(id) {
  const c = $(id), dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
  const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
  g.font = '11px system-ui, sans-serif';
  return {g: g, w: w, h: h};
}

// series: [{name, color, vals: [..], dash}], every: seconds per value, span: seconds of the axis
function trendChart(id, series, every, span, opt) {
  opt = opt || {};
  const q = prepCanvas(id), g = q.g, w = q.w, h = q.h;
  const cGrid = cv('--grid'), cMuted = cv('--muted'), cText = cv('--text2');
  const L = 48, R = 8, T = 22, B = 20, pw = w - L - R, ph = h - T - B;
  let lo = Infinity, hi = -Infinity;
  series.forEach(s => s.vals.forEach(v => { if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }));
  if (!isFinite(lo)) { g.fillStyle = cMuted; g.fillText(t('waiting for data…'), L + 8, T + ph / 2); return; }
  const minSpan = opt.minSpan || 1;
  if (hi - lo < minSpan) { const m = (hi + lo) / 2; lo = m - minSpan / 2; hi = m + minSpan / 2; }
  const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
  if (opt.min != null) lo = Math.max(lo, opt.min);
  const X = s => L + pw - s / span * pw, Y = v => T + (1 - (v - lo) / (hi - lo)) * ph;
  g.lineWidth = 1; g.strokeStyle = cGrid; g.fillStyle = cMuted;
  const dec = opt.dec != null ? opt.dec : 1;
  for (let i = 0; i <= 4; i++) {
    const v = lo + (hi - lo) * i / 4, y = Y(v);
    g.beginPath(); g.moveTo(L, y); g.lineTo(L + pw, y); g.stroke();
    g.textAlign = 'right'; g.fillText(fmt(v, dec), L - 4, y + 3);
  }
  g.textAlign = 'center';
  for (let i = 0; i <= 4; i++) {
    const s = span * (4 - i) / 4;
    const lab = s === 0 ? t('now') : (span >= 7200 ? '−' + fmt(s / 3600, 0) + ' h' : '−' + fmt(s / 60, 0) + ' min');
    g.fillText(lab, Math.min(Math.max(X(s), L + 14), L + pw - 14), h - 5);
  }
  series.forEach(sr => {
    const n = sr.vals.length;
    g.strokeStyle = sr.color; g.lineWidth = 1.8; g.setLineDash(sr.dash ? [6, 4] : []); g.beginPath();
    let pen = false, last = null;
    sr.vals.forEach((v, i) => {
      const age = (n - 1 - i) * every;
      if (age > span || v == null) { pen = false; return; }
      const x = X(age), y = Y(Math.min(Math.max(v, lo), hi));
      if (pen) g.lineTo(x, y); else g.moveTo(x, y);
      pen = true; last = [x, y];
    });
    g.stroke(); g.setLineDash([]);
    if (last) { g.fillStyle = sr.color; g.beginPath(); g.arc(last[0], last[1], 2.5, 0, 7); g.fill(); }
  });
  let lx = L;
  g.textAlign = 'left';
  series.forEach(sr => {
    if (!sr.name) return;
    g.strokeStyle = sr.color; g.lineWidth = 2; g.setLineDash(sr.dash ? [5, 3] : []);
    g.beginPath(); g.moveTo(lx, 11); g.lineTo(lx + 14, 11); g.stroke(); g.setLineDash([]);
    g.fillStyle = cText; g.fillText(sr.name, lx + 18, 15);
    lx += 30 + g.measureText(sr.name).width;
  });
}

// How long ago (seconds since 1970)
function age(ts) {
  if (!ts) return t('never');
  const s = Date.now() / 1000 - ts;
  return s < 90 ? t('just now') : s < 5400 ? t('{n} min ago', {n: Math.round(s / 60)}) : s < 172800 ? t('{n} h ago', {n: Math.round(s / 3600)}) : t('{n} days ago', {n: Math.round(s / 86400)});
}

// Web addresses in a text from outside: everything is escaped, only http and https become links
function links(text) {
  let out = '', at = 0;
  for (const m of String(text).matchAll(/https?:\/\/[^\s<>"]+/gi)) {
    const u = m[0].replace(/[.,;:!?)\]}']+$/, '');
    out += esc(text.slice(at, m.index)) + '<a href="' + esc(u) + '" target="_blank" rel="noopener noreferrer nofollow">' + esc(u) + '</a>';
    at = m.index + u.length;
  }
  return out + esc(String(text).slice(at));
}

// List and open entry (.split): on a narrow window the entry replaces the list, the back button of the browser returns to it
function openView(el) {
  if (el.classList.contains('open')) return;
  el.classList.add('open');
  if (innerWidth <= 760) { history.pushState({view: 1}, ''); scrollTo(0, 0); }
}
function closeView(el) { if (history.state && history.state.view) history.back(); else { el.classList.remove('open'); el.dispatchEvent(new Event('viewclosed')); } }
addEventListener('popstate', () => document.querySelectorAll('.split.open').forEach(el => { el.classList.remove('open'); el.dispatchEvent(new Event('viewclosed')); }));

// Header every 5 s, page content through its own loop
async function headerLoop() {
  if (!document.hidden) { try { hdr(await getJSON('/api/status')); } catch (e) { } }
  setTimeout(headerLoop, 5000);
}
