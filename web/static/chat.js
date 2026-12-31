/* Page Messages: list of chats on the left, conversation on the right. Asks /api/mesh every 2 s and loads a
   conversation only when it has changed. All texts from the mesh are escaped (esc). */
const MC = {
  id: null, chats: [], slots: [], msgs: [], more: false, max: 160, ver: null, busy: false,

  async start() {
    $('m_text').addEventListener('input', () => MC.count());
    $('m_msgs').addEventListener('click', e => {
      const b = e.target.closest('[data-again]'), n = e.target.closest('[data-name]');
      if (b) MC.again(+b.dataset.again);
      else if (e.target.closest('[data-more]')) MC.older();
      else if (n) { $('m_text').value = '@[' + n.dataset.name + '] ' + $('m_text').value; $('m_text').focus(); MC.count(); }
    });
    $('m_list').addEventListener('click', e => {
      const b = e.target.closest('[data-id]');
      if (b) MC.open(b.dataset.id);
      else if (e.target.closest('[data-new]')) SHARE.create(async id => { MC.ver = null; await MC.poll(); if (id) MC.open(id); });
    });
    document.addEventListener('click', e => { if (!e.target.closest('#m_menu summary')) $('m_menu').open = false; });
    $('mc').addEventListener('viewclosed', () => { MC.id = null; MC.list(); });
    const want = new URLSearchParams(location.search).get('chat');
    if (want) await MC.open(want);
    MC.loop();
  },
  async loop() {
    if (!document.hidden) { try { await MC.poll(); } catch (e) { } }
    setTimeout(MC.loop, 2000);
  },
  async poll() {
    const d = await getJSON('/api/mesh');
    MC.chats = d.chats; MC.slots = d.node.channels;
    $('m_state').textContent = d.node.state === 'online' ? '' : t(d.node.state === 'off' ? 'No node address set (page Node)' : 'The node is not connected (page Node)');
    if (d.ver !== MC.ver) { MC.ver = d.ver; MC.list(); if (MC.id) await MC.load(); }
  },
  time(ts) {
    const a = new Date(ts * 1000), now = new Date();
    const h = a.toLocaleTimeString(LOCALE, {hour: '2-digit', minute: '2-digit'});
    return a.toDateString() === now.toDateString() ? h : a.toLocaleDateString(LOCALE, {day: '2-digit', month: '2-digit'}) + ' ' + h;
  },
  day(ts) {
    const a = new Date(ts * 1000), d = new Date(), today = d.toDateString();
    d.setDate(d.getDate() - 1);
    return a.toDateString() === today ? t('Today') : a.toDateString() === d.toDateString() ? t('Yesterday') : a.toLocaleDateString(LOCALE, {weekday: 'long', day: '2-digit', month: '2-digit', year: 'numeric'});
  },
  list() {
    let html = '<button type="button" data-new="1">+ ' + esc(t('New channel')) + '</button>', dm = null;
    for (const c of MC.chats) {
      if (c.dm !== dm) { dm = c.dm; html += '<div class="mgroup">' + esc(t(dm ? 'Direct messages' : 'Channels')) + '</div>'; }
      const l = c.last;
      html += '<button type="button" data-id="' + esc(c.id) + '" class="' + (c.id === MC.id ? 'sel' : '') + '"><span class="l1"><b data-noi18n>' + (c.fav ? '★ ' : '') + esc(c.name) + '</b>' +
        (c.unread ? '<span class="n" data-noi18n>' + (c.mention ? '@ ' : '') + c.unread + '</span>' : '') + '</span><span class="l2"><span data-noi18n>' +
        (l ? (l.own ? esc(t('Me')) + ': ' : '') + esc(l.text) : '') + '</span><small data-noi18n>' + (l ? MC.time(l.ts) : '') + '</small></span></button>';
    }
    $('m_list').innerHTML = html + (MC.chats.length ? '' : '<div class="hint">' + esc(t('No channels yet.')) + '</div>');
  },
  async open(id) {
    MC.id = id; MC.msgs = []; $('m_text').value = ''; $('m_msg').textContent = '';
    openView($('mc'));
    await MC.load(true); MC.list();
  },
  close() { closeView($('mc')); },
  async load(bottom) {
    const id = MC.id, d = await getJSON('/api/chat?id=' + encodeURIComponent(id));
    if (id !== MC.id) return;
    const old = d.messages.length ? MC.msgs.filter(m => m.id < d.messages[0].id) : [];
    if (!old.length) MC.more = d.more;
    MC.msgs = old.concat(d.messages); MC.max = d.max;
    $('m_name').textContent = d.name;
    $('m_del').hidden = !id.startsWith('d-') || !d.messages.length;
    $('m_qr').hidden = $('m_cdel').hidden = id.startsWith('d-');
    $('m_menu').hidden = id.startsWith('d-') && !d.messages.length;
    $('m_text').disabled = !!d.blocked; $('m_text').placeholder = d.blocked ? trServer(d.blocked) : t(d.place ? 'Message, your position is added' : 'Message');
    MC.show(bottom); MC.count();
    const c = MC.chats.find(x => x.id === id);
    if (d.messages.length && (!c || c.unread) && !document.hidden) postJSON('/api/read', {id: id});
  },
  status(m) {
    if (!m.own) return [m.hops == null ? '' : m.hops === 0 ? t('direct') : m.hops === 1 ? t('1 hop') : t('{n} hops', {n: m.hops}), m.snr == null ? '' : 'SNR ' + fmt(m.snr, 1)].filter(Boolean).join(' · ');
    const s = {pending: 'sending', delivered: 'delivered', unconfirmed: 'not confirmed', failed: 'not sent'}[m.status] || 'sent';
    return t(s) + (m.note && (m.status === 'delivered' || m.status === 'failed') ? ' (' + trServer(m.note) + ')' : '') + MC.repeaters(m);
  },
  repeaters(m) {        // how many passed it on; for a delivered message with a known route the note already says it
    if (m.reps == null || (m.status === 'delivered' && !m.note.startsWith('flood'))) return '';
    return ', ' + (m.reps === 0 ? t('no repeater heard') : m.reps === 1 ? t('1 repeater') : t('{n} repeaters', {n: m.reps}));
  },
  show(bottom) {
    const box = $('m_msgs'), stick = bottom || box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    const dm = MC.id.startsWith('d-');
    let html = MC.more ? '<button type="button" class="btn btn-ghost btn-sm" data-more="1">' + esc(t('Older messages')) + '</button>' : '';
    let day = '';
    for (const m of MC.msgs) {
      const on = MC.day(m.ts);
      if (on !== day) { day = on; html += '<div class="mday" data-noi18n>' + esc(on) + '</div>'; }
      let who = m.from, text = m.text;
      if (m.own) who = t('Me');
      else if (!dm) { const i = text.indexOf(': '); if (i > 0 && i <= 40) { who = text.slice(0, i); text = text.slice(i + 2); } }
      html += '<div class="mmsg' + (m.own ? ' own' : '') + (m.mention ? ' me' : '') + ' ' + esc(m.status) + '"><div class="h"><b data-noi18n' + (m.own || dm ? '' : ' data-name="' + esc(who) + '"') + '>' + esc(who) +
        '</b><span data-noi18n>' + [MC.status(m), new Date(m.ts * 1000).toLocaleTimeString(LOCALE, {hour: '2-digit', minute: '2-digit'})].filter(Boolean).map(esc).join(' · ') + '</span></div><div data-noi18n>' + links(text) + '</div>' +
        (m.status === 'failed' || m.status === 'unconfirmed' ? '<button type="button" class="btn btn-ghost btn-sm" data-again="' + m.id + '">' + esc(t('Send again')) + '</button>' : '') + '</div>';
    }
    box.innerHTML = html || '<div class="hint">' + esc(t('No messages yet.')) + '</div>';
    if (stick) box.scrollTop = box.scrollHeight;
  },
  async older() {
    const id = MC.id, box = $('m_msgs'), h = box.scrollHeight;
    const d = await getJSON('/api/chat?id=' + encodeURIComponent(id) + '&before=' + MC.msgs[0].id);
    if (id !== MC.id) return;
    MC.more = d.more; MC.msgs = d.messages.concat(MC.msgs); MC.show();
    box.scrollTop = box.scrollHeight - h;
  },
  count() {
    const s = $('m_text').value.trim(), left = MC.max - new TextEncoder().encode(s).length;
    $('m_left').textContent = MC.id ? left : '';
    $('m_send').disabled = MC.busy || !MC.id || $('m_text').disabled || !s || left < 0;
  },
  say(r) { $('m_msg').textContent = r.data.ok ? '' : t(r.data.msg || 'Error'); },
  async send() {
    if ($('m_send').disabled) return;
    const text = $('m_text').value.trim();
    MC.busy = true; MC.count(); $('m_text').value = '';
    try {
      const r = await postJSON('/api/send', {id: MC.id, text: text});
      MC.say(r); await MC.load(true);
    } catch (e) { $('m_text').value = text; $('m_msg').textContent = t('No connection to the device'); }
    MC.busy = false; MC.count(); $('m_text').focus();
  },
  async again(n) { MC.say(await postJSON('/api/resend', {id: MC.id, msg: n})); MC.msgs = []; await MC.load(true); },
  async del() {
    if (!confirm(t('Delete this conversation on the Tab5? The contact stays.'))) return;
    MC.gone(await postJSON('/api/node', {op: 'chat_delete', id: MC.id}));
  },
  async delChannel() {
    const c = MC.slots.find(x => x.id === MC.id);
    if (!c) { $('m_msg').textContent = t('The channel does not exist any more'); return; }
    if (!confirm(t('Delete the channel “{n}” on the node, with its messages on the Tab5?', {n: c.name}))) return;
    MC.gone(await postJSON('/api/node', {op: 'channel_delete', slot: c.slot, id: c.id}));
  },
  gone(r) {
    MC.say(r); if (r.data.ok) { MC.id = null; MC.msgs = []; $('m_name').textContent = ''; $('m_msgs').innerHTML = ''; $('m_del').hidden = $('m_qr').hidden = $('m_cdel').hidden = $('m_menu').hidden = true; $('m_text').disabled = true; if ($('mc').classList.contains('open')) closeView($('mc')); MC.count(); MC.poll(); }
  }
};
