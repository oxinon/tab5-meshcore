/* Page Map: own node and the contacts that have sent a position, drawn on a <canvas>. GET /api/map?from= (100 contacts at a time), /api/map?way=<key>.
   Map pictures: TopPlusOpen of the BKG, as on the display (tiles.py). The browser loads them itself, only while the page is open.
   Positions: x, y from 0 to 1 over the whole world (web mercator); zoom may be a fraction, the pictures of the nearest whole number are scaled. */
const MAP = {
  URL: 'https://sgx.geodatenzentrum.de/wmts_topplus_open/tile/1.0.0/web/default/WEBMERCATOR/{z}/{y}/{x}.png',
  MIN: 3, MAX: 17, KEEP: 400,
  COLORS: {0: '#1565c0', 1: '#2e7d32', 2: '#c62828', 3: '#6a1b9a', 4: '#00838f'},
  TYPES: {1: 'Chat', 2: 'Repeater', 3: 'Room', 4: 'Sensor'},
  x: .5, y: .33, z: null, sel: null, me: null, list: [], all: 0, ver: null, way: null, hide: new Set(), tiles: new Map(), hits: [], failed: 0, loaded: 0, pend: false,

  /* ---- positions ---- */
  project(lat, lon) { const s = Math.sin(Math.max(-85, Math.min(85, lat)) * Math.PI / 180); return [(lon + 180) / 360, .5 - Math.log((1 + s) / (1 - s)) / 4 / Math.PI]; },
  km(a, b) {
    const r = v => v * Math.PI / 180, dy = Math.sin(r(b[0] - a[0]) / 2), dx = Math.sin(r(b[1] - a[1]) / 2);
    return 12742 * Math.asin(Math.min(1, Math.sqrt(dy * dy + Math.cos(r(a[0])) * Math.cos(r(b[0])) * dx * dx)));
  },
  size() { const c = $('map'); return [c.clientWidth, c.clientHeight]; },
  screen(p) { const [w, h] = MAP.size(), s = 256 * 2 ** MAP.z; return [(p[0] - MAP.x) * s + w / 2, (p[1] - MAP.y) * s + h / 2]; },
  limit() { MAP.z = Math.max(MAP.MIN, Math.min(MAP.MAX, MAP.z)); MAP.x = Math.max(0, Math.min(1, MAP.x)); MAP.y = Math.max(0, Math.min(1, MAP.y)); },
  zoom(step, px, py) {                          // the place at px, py stays where it is
    const [w, h] = MAP.size(), dx = (px == null ? w / 2 : px) - w / 2, dy = (py == null ? h / 2 : py) - h / 2, old = 256 * 2 ** MAP.z;
    const wx = MAP.x + dx / old, wy = MAP.y + dy / old;
    MAP.z += step; MAP.limit();
    const s = 256 * 2 ** MAP.z;
    MAP.x = wx - dx / s; MAP.y = wy - dy / s; MAP.limit(); MAP.redraw();
  },
  // Shows all points, beside or above the information about a contact and left of the buttons
  fit(pts) {
    if (!pts.length) return;
    const [W, H] = MAP.size(), box = $('m_info'), side = W > 760, bw = box.hidden ? 0 : box.offsetWidth + 20, bh = box.hidden ? 0 : box.offsetHeight + 38;
    const l = side ? bw + 30 : 30, r = side ? 170 : 75, up = 35, b = side ? 45 : bh + 20, w = Math.max(80, W - l - r), h = Math.max(80, H - up - b);
    const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]), a = Math.min(...xs), e = Math.max(...xs), c = Math.min(...ys), d = Math.max(...ys);
    MAP.z = Math.min(13, Math.log2(w / 256 / Math.max(e - a, 1e-9)), Math.log2(h / 256 / Math.max(d - c, 1e-9)));
    MAP.z = side ? Math.floor(MAP.z) : Math.floor(MAP.z * 2) / 2;                         // whole numbers look best
    const s = 256 * 2 ** MAP.z;
    MAP.x = (a + e) / 2 + (r - l) / 2 / s; MAP.y = (c + d) / 2 + (b - up) / 2 / s;
    MAP.limit(); MAP.redraw();
  },
  points() { return MAP.list.filter(c => !MAP.hide.has(c.type)).concat(MAP.me ? [MAP.me] : []); },
  showAll() { MAP.fit(MAP.points().map(c => c.p)); },
  showMe() { if (!MAP.me) return; [MAP.x, MAP.y] = MAP.me.p; MAP.z = Math.max(MAP.z || 0, 12); MAP.redraw(); },

  /* ---- drawing ---- */
  redraw() { if (!MAP.pend) { MAP.pend = true; requestAnimationFrame(() => { MAP.pend = false; MAP.draw(); }); } },
  tile(z, x, y, load) {
    const k = z + '/' + x + '/' + y;
    let i = MAP.tiles.get(k);
    if (i) { MAP.tiles.delete(k); MAP.tiles.set(k, i); return i.ok ? i : null; }          // the latest used at the end
    if (!load) return null;
    i = new Image(); i.referrerPolicy = 'no-referrer';
    i.onload = () => { i.ok = true; MAP.loaded++; MAP.failed = 0; MAP.redraw(); };
    i.onerror = () => { MAP.failed++; setTimeout(() => { MAP.tiles.delete(k); MAP.redraw(); }, 15000); MAP.redraw(); };
    i.src = MAP.URL.replace('{z}', z).replace('{y}', y).replace('{x}', x);
    MAP.tiles.set(k, i);
    while (MAP.tiles.size > MAP.KEEP) MAP.tiles.delete(MAP.tiles.keys().next().value);
    return null;
  },
  draw() {
    const c = $('map'), [w, h] = MAP.size(), dpr = devicePixelRatio || 1;
    if (!w || !h || MAP.z === null) return;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
    const g = c.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = cv('--field'); g.fillRect(0, 0, w, h);
    const z = Math.max(MAP.MIN, Math.min(MAP.MAX, Math.round(MAP.z))), n = 2 ** z, s = 256 * 2 ** (MAP.z - z), left = MAP.x * n * s - w / 2, top = MAP.y * n * s - h / 2;
    for (let ty = Math.max(0, Math.floor(top / s)); ty <= Math.min(n - 1, Math.floor((top + h) / s)); ty++)
      for (let tx = Math.max(0, Math.floor(left / s)); tx <= Math.min(n - 1, Math.floor((left + w) / s)); tx++) {
        const x0 = Math.round(tx * s - left), y0 = Math.round(ty * s - top), x1 = Math.round((tx + 1) * s - left), y1 = Math.round((ty + 1) * s - top);
        const i = MAP.tile(z, tx, ty, true);
        if (i) { g.drawImage(i, x0, y0, x1 - x0, y1 - y0); continue; }
        for (let up = 1; up <= 5 && z - up >= MAP.MIN; up++) {                            // until it is there: the part of a coarser picture
          const f = 2 ** up, j = MAP.tile(z - up, Math.floor(tx / f), Math.floor(ty / f), false);
          if (j) { g.drawImage(j, tx % f * 256 / f, ty % f * 256 / f, 256 / f, 256 / f, x0, y0, x1 - x0, y1 - y0); break; }
        }
      }
    MAP.drawWay(g); MAP.drawMarks(g, w, h);
    const f = $('m_fail'); f.hidden = MAP.failed < 3 || MAP.loaded > 0 && MAP.failed < 8;
  },
  drawWay(g) {                                  // yellow where a repeater without a known position is left out
    if (!MAP.way || MAP.way.key !== MAP.sel) return;
    let last = null, gap = false;
    g.lineWidth = 4; g.lineCap = 'round';
    for (const p of MAP.way.points) {
      if (!p) { gap = true; continue; }
      const q = MAP.screen(MAP.project(p[0], p[1]));
      if (last) { g.strokeStyle = gap ? '#e69500' : '#1565c0'; g.beginPath(); g.moveTo(...last); g.lineTo(...q); g.stroke(); }
      last = q; gap = false;
    }
  },
  drawMarks(g, w, h) {
    const todo = [];
    for (const c of MAP.points()) { const [x, y] = MAP.screen(c.p); if (x > -12 && x < w + 12 && y > -12 && y < h + 12) todo.push([c, x, y]); }
    const rank = t => t[0].key === MAP.sel ? 2 : t[0].type ? 0 : 1;
    todo.sort((a, b) => rank(a) - rank(b) || a[0].seen - b[0].seen);                    // on top: the selected one, the own node, the latest heard
    for (const [c, x, y] of todo) {
      const r = c.key === MAP.sel || !c.type ? 11 : 8;
      g.beginPath(); g.arc(x, y, r + 2.5, 0, 7); g.fillStyle = '#fff'; g.fill();
      g.beginPath(); g.arc(x, y, r, 0, 7); g.fillStyle = MAP.COLORS[c.type] || '#555'; g.fill();
    }
    MAP.hits = todo;
    const taken = [], font = (getComputedStyle(document.body).fontFamily || 'sans-serif');
    g.font = '600 12.5px ' + font; g.textBaseline = 'middle'; g.textAlign = 'left';
    for (const [c, x, y] of todo.slice().reverse()) {                                     // names do not cover each other
      let name = c.name; if (name.length > 28) name = name.slice(0, 27) + '…';
      const tw = g.measureText(name).width + 10, bx = x + 16 + tw < w ? x + 15 : x - 15 - tw, by = y - 10;
      if (bx < 0 || taken.some(([a, b, q]) => bx < a + q + 4 && a < bx + tw + 4 && by < b + 21 && b < by + 21)) continue;
      taken.push([bx, by, tw]);
      g.fillStyle = 'rgba(255,255,255,.88)'; g.fillRect(bx, by, tw, 20);
      g.fillStyle = '#111'; g.fillText(name, bx + 5, y + .5);
    }
  },

  /* ---- operation ---- */
  pos(e) { const c = $('map'), r = c.getBoundingClientRect(); return [(e.clientX - r.left) * c.clientWidth / r.width, (e.clientY - r.top) * c.clientHeight / r.height]; },
  listen() {
    const c = $('map'), on = new Map();
    let moved = 0, far = 0;
    const dist = () => { const [a, b] = [...on.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]); };
    c.addEventListener('pointerdown', e => { c.setPointerCapture(e.pointerId); if (!on.size) moved = 0; on.set(e.pointerId, MAP.pos(e)); if (on.size === 2) { far = dist(); moved = 99; } });
    c.addEventListener('pointermove', e => {
      const old = on.get(e.pointerId);
      if (!old) return;
      const p = MAP.pos(e), s = 256 * 2 ** MAP.z * on.size;                               // two fingers: each moves half
      moved += Math.hypot(p[0] - old[0], p[1] - old[1]);
      on.set(e.pointerId, p);
      if (moved < 5) return;
      MAP.x -= (p[0] - old[0]) / s; MAP.y -= (p[1] - old[1]) / s; MAP.limit();
      if (on.size === 2) { const d = dist(), [a, b] = [...on.values()]; if (d > 10 && far > 10) MAP.zoom(Math.log2(d / far), (a[0] + b[0]) / 2, (a[1] + b[1]) / 2); far = d; }
      MAP.redraw();
    });
    const up = e => { if (on.delete(e.pointerId) && !on.size && moved < 5 && e.type === 'pointerup') MAP.tap(...MAP.pos(e)); };
    c.addEventListener('pointerup', up); c.addEventListener('pointercancel', up);
    c.addEventListener('dblclick', e => MAP.zoom(1, ...MAP.pos(e)));
    c.addEventListener('wheel', e => { e.preventDefault(); MAP.zoom(Math.max(-1, Math.min(1, -e.deltaY * (e.deltaMode ? 20 : 1) / 300)), ...MAP.pos(e)); }, {passive: false});
    c.addEventListener('keydown', e => {
      const step = {ArrowLeft: [-120, 0], ArrowRight: [120, 0], ArrowUp: [0, -120], ArrowDown: [0, 120]}[e.key], s = 256 * 2 ** MAP.z;
      if (step) { MAP.x += step[0] / s; MAP.y += step[1] / s; MAP.limit(); MAP.redraw(); }
      else if (e.key === '+' || e.key === '-') MAP.zoom(e.key === '+' ? 1 : -1);
      else if (e.key === 'Escape') MAP.select(null);
      else return;
      e.preventDefault();
    });
    new ResizeObserver(MAP.redraw).observe(c);
    $('m_types').addEventListener('click', e => {
      const b = e.target.closest('[data-type]'); if (!b) return;
      const k = +b.dataset.type; MAP.hide.has(k) ? MAP.hide.delete(k) : MAP.hide.add(k);
      b.setAttribute('aria-pressed', !MAP.hide.has(k)); MAP.redraw();
    });
    const full = $('m_full'), box = $('m_box');
    if (!box.requestFullscreen) full.hidden = true;
    full.addEventListener('click', () => document.fullscreenElement ? document.exitFullscreen() : box.requestFullscreen());
  },
  tap(x, y) {
    let best = null;
    for (const [c, px, py] of MAP.hits) { const d = Math.hypot(px - x, py - y); if (d <= 20 && (!best || d <= best[0])) best = [d, c.key]; }
    MAP.select(best && best[1]);
  },
  async select(key, show) {
    MAP.sel = key; MAP.way = null; MAP.info(); MAP.redraw();
    const c = MAP.list.find(x => x.key === key);
    if (!key || !c && MAP.me && MAP.me.key === key) return;
    const d = await getJSON('/api/map?way=' + key).catch(() => null);
    if (!d || MAP.sel !== key) return;
    MAP.way = {key: key, points: d.points, names: d.way}; MAP.info();
    if (show) MAP.fit((d.points.filter(Boolean).length ? d.points.filter(Boolean).map(p => MAP.project(p[0], p[1])) : c ? [c.p] : []));
    MAP.redraw();
  },
  info() {
    const c = MAP.sel && MAP.points().concat(MAP.list).find(x => x.key === MAP.sel), box = $('m_info');
    box.hidden = !c;
    if (!c) return;
    const own = !c.type, w = MAP.way && MAP.way.names.map(x => x[1] ? x[1] + (x[2] ? '' : '?') : x[0]).join(' → ');
    const hops = c.hops == null ? t('no route yet') : c.hops === 0 ? t('direct') : c.hops === 1 ? t('1 hop') : t('{n} hops', {n: c.hops});
    const km = !own && MAP.me ? MAP.km(MAP.me.ll, c.ll) : null;
    const rows = own ? [[t('Position'), c.ll.map(v => fmt(v, 5)).join(' / ')], [t('Source'), t({fix: 'GPS', search: 'GPS is searching'}[c.gps] || 'entered in the settings')]]
      : [[t('Route'), hops + (w ? ' · ' + w : '')], [t('Last advert'), age(c.seen)], [t('Distance'), km == null ? '–' : fmt(km, km < 20 ? 1 : 0) + ' km']];
    box.innerHTML = '<div class="mi_h"><b data-noi18n>' + (c.fav ? '★ ' : '') + esc(c.name) + '</b><small>' + esc(t(own ? 'This node' : MAP.TYPES[c.type] || '?')) + '</small><button type="button" onclick="MAP.select(null)" aria-label="' + esc(t('Close')) + '" data-noi18n>✕</button></div>' +
      rows.map(r => '<div class="kv"><span data-noi18n>' + esc(r[0]) + '</span><span data-noi18n>' + esc(r[1]) + '</span></div>').join('') +
      (own ? '' : '<div class="btns">' + (c.type === 1 || c.type === 3 ? '<a class="btn primary" href="/?chat=d-' + esc(c.key) + '">' + esc(t('Message')) + '</a>' : '') + '<a class="btn" href="/contacts?open=' + esc(c.key) + '">' + esc(t('Contact')) + '</a></div>');
  },

  /* ---- data ---- */
  async load() {
    let from = 0, list = [], d;
    do {
      d = await getJSON('/api/map?from=' + from);
      const m = d.me;
      MAP.me = m && m.pos ? {key: m.key, name: m.name || t('Me'), type: 0, gps: m.gps, seen: 0, ll: m.pos, p: MAP.project(...m.pos)} : null;
      if (!from && d.ver === MAP.ver) { MAP.info(); MAP.redraw(); return; }              // only the own position may have changed
      list = list.concat(d.contacts.map(c => ({key: c[0], name: c[1] || c[0].slice(0, 8), type: c[2], ll: [c[3], c[4]], p: MAP.project(c[3], c[4]), seen: c[5], hops: c[6], fav: c[7]})));
      from += d.contacts.length;
    } while (d.contacts.length && from < d.total);
    MAP.list = list; MAP.ver = d.ver;
    $('m_count').textContent = t('{n} of {m} contacts with position', {n: list.length, m: d.all});
    MAP.info(); MAP.redraw();
  },
  async start() {
    const year = new Date().getFullYear();
    $('m_year').textContent = '© BKG (' + year + ')';
    MAP.listen();
    try { await MAP.load(); } catch (e) { $('m_count').textContent = t('Not allowed, or no connection'); }
    const key = new URLSearchParams(location.search).get('key');
    [MAP.x, MAP.y] = MAP.project(51.2, 10.4); MAP.z = 6;                                  // nothing known yet: Germany
    if (MAP.me) MAP.showMe(); else MAP.showAll();
    if (/^[0-9a-f]{64}$/.test(key || '')) await MAP.select(key, true);
    MAP.redraw();
    setInterval(() => { if (!document.hidden) MAP.load().catch(() => {}); }, 15000);
  }
};
