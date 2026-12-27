/* =====================================================================
   Menu and settings (shell.js)
   Burger menu · light/dark · colour scheme blue/red · language German/English
   Include at the end of <body>. /ui.js in <head> sets theme and colour scheme
   before the first drawing.

   Every browser remembers light/dark and language itself (oxinonTheme, oxinonLang).
   The colour scheme is a setting of the device (web.color_variant) and applies
   to all browsers – the switch in the menu saves it on the server (POST /api/web).
   ===================================================================== */
const STORE = 'oxinon';   // prefix of the settings stored in the browser: oxinonTheme, oxinonLang

/* ── Login: session expired (401) -> to the login page, then back ── */
(() => {
    const orig = window.fetch.bind(window);
    let gone = false;
    window.fetch = async (...a) => {
        const r = await orig(...a);
        if (r.status === 401 && !gone && location.pathname !== '/login') {
            gone = true;
            location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
        }
        return r;
    };
    // User in header and menu
    orig('/api/auth').then(r => r.ok ? r.json() : null).then(d => {
        if (!d) return;
        const set = (id, v) => { const e = document.getElementById(id); if (e) e.textContent = v; };
        const tr = s => (window.t ? t(s) : s);
        set('uAv', (d.user || '?').slice(0, 2));
        set('uName', d.user);
        set('uConn', d.secure ? tr('encrypted (HTTPS)') : tr('not encrypted (HTTP)'));
        set('mUser', d.user);
        set('mConn', d.secure ? tr('encrypted (HTTPS)') : tr('not encrypted (HTTP)'));
        const chip = document.getElementById('userChip'); if (chip) chip.classList.toggle('plain', !d.secure);
    }).catch(() => {});
})();

/* ── Burger menu (account, appearance, pages, this page, quick access, info) ── */
function toggleMenu(force) {
    const panel = document.getElementById('menuPanel');
    const open = force != null ? force : !panel.classList.contains('open');
    if (open) buildThis();
    panel.classList.toggle('open', open);
    document.getElementById('menuOverlay').classList.toggle('open', open);
    document.querySelector('.menu-btn').setAttribute('aria-expanded', open ? 'true' : 'false');
}
function openMenu() { toggleMenu(true); }
function closeMenu() { toggleMenu(false); }
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeMenu(); });

/* "This page": links to the visible panels or the tabs of the settings */
const ICON_JUMP = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
function buildThis() {
    const box = document.getElementById('menuThis');
    if (!box) return;
    const esc2 = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
    const items = [];
    const tabs = document.querySelectorAll('#tabs button, #tabs a');
    if (tabs.length) {
        tabs.forEach((b, i) => items.push({ text: b.textContent.trim(), go: () => b.click(), active: b.classList.contains('active') || b.getAttribute('aria-selected') === 'true' }));
    } else {
        document.querySelectorAll('.wrap .card').forEach(c => {
            if (!c.offsetParent || c.closest('.card') !== c) return;
            const h = c.querySelector(':scope > h2, :scope > .cardhead h2');
            const tx = h && h.textContent.replace(/\s+/g, ' ').trim();
            if (tx) items.push({ text: tx, go: () => c.scrollIntoView({ behavior: 'smooth', block: 'start' }) });
        });
    }
    window.__thisItems = items;
    box.innerHTML = items.length
        ? items.map((it, i) => '<button type="button" class="settings-row' + (it.active ? ' active' : '') + '" onclick="closeMenu();window.__thisItems[' + i + '].go()">' +
            '<span class="settings-row-icon">' + ICON_JUMP + '</span><span class="settings-row-text">' + esc2(it.text) + '</span><span class="settings-row-arrow">›</span></button>').join('')
        : '<p class="s-note">' + (window.t ? t('Nothing to jump to on this page.') : 'Nothing to jump to on this page.') + '</p>';
}

/* ── Light / dark ────────────────────────────────────────────────── */
function setTheme(theme, notify) {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem(STORE + 'Theme', theme); } catch (e) { }
    markSettings();
    // Pages with charts draw again with the new colours at this event
    if (notify !== false) window.dispatchEvent(new CustomEvent('themechange', { detail: theme }));
}
function toggleDarkMode() { setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'); }

/* ── Scaling and page width (remembered per browser, /ui.js sets them before the first drawing) ── */
function setZoom(z) {
    document.documentElement.style.setProperty('--ui-zoom', z);
    try { localStorage.setItem(STORE + 'Zoom', String(z)); } catch (e) { }
    markSettings();
    window.dispatchEvent(new Event('resize'));
}
function setWidth(w) {
    document.documentElement.dataset.width = w;
    try { localStorage.setItem(STORE + 'Width', w); } catch (e) { }
    markSettings();
    window.dispatchEvent(new Event('resize'));
}

/* ── Colour scheme (global, server setting web.color_variant) ────── */
async function setAccent(a) {
    const old = document.documentElement.dataset.accent;
    document.documentElement.dataset.accent = a;
    markSettings();
    window.dispatchEvent(new CustomEvent('themechange', { detail: document.documentElement.dataset.theme }));
    try {
        const r = await fetch('/api/web', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ color_variant: a }) });
        const d = await r.json(); if (!d.ok) throw new Error('save');
    } catch (e) { document.documentElement.dataset.accent = old; markSettings(); }
}

/* ── Sprache ──────────────────────────────────────────────────────── */
function setLang(l) {
    try { localStorage.setItem(STORE + 'Lang', l); } catch (e) { }
    location.reload();   // load again, so that language pack, number format and server texts change cleanly
}
function markSettings() {
    const d = document.documentElement;
    const press = (attr, val) => document.querySelectorAll('[' + attr + ']').forEach(b =>
        b.setAttribute('aria-pressed', b.getAttribute(attr) === val ? 'true' : 'false'));
    press('data-set-accent', d.dataset.accent || 'blue');
    press('data-set-theme', d.dataset.theme || 'dark');
    press('data-set-width', d.dataset.width || 'full');
    const z = parseFloat(getComputedStyle(d).getPropertyValue('--ui-zoom')) || 1;
    press('data-set-zoom', String(z));
    const ls = document.getElementById('langSel'); if (ls) ls.value = window.APP_LANG || 'de';
}
markSettings();

/* ── Clock in the header ── */
if (window.clockTick) { clockTick(); setInterval(clockTick, 10000); }
