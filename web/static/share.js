/* New channel and QR code of a channel, for the pages Messages and Node. Shown on top of the page in a <dialog>.
   POST /api/node {op: channel_add, name, private | key} -> {ok, id}, {op: channel_share, id} -> {ok, name, text: link, qr: rows}. */
const SHARE = {
  box: null, after: null,

  open(html) {
    if (!SHARE.box) {
      SHARE.box = document.createElement('dialog');
      SHARE.box.className = 'card';
      SHARE.box.style.cssText = 'margin:auto;width:min(94vw,440px);max-height:94vh;overflow:auto;color:var(--text)';
      (document.querySelector('.wrap') || document.body).appendChild(SHARE.box);
    }
    SHARE.box.innerHTML = html;
    if (!SHARE.box.open) SHARE.box.showModal();
  },
  close() { SHARE.box.close(); SHARE.box.innerHTML = ''; },

  // after(id) is called when the channel exists
  create(after) {
    SHARE.after = after;
    SHARE.open('<form onsubmit="SHARE.add(); return false"><div class="cardhead"><h2>' + esc(t('New channel')) + '</h2></div>' +
      '<label for="sh_name">' + esc(t('Name')) + '</label><input id="sh_name" maxlength="31" autocomplete="off" required>' +
      '<label class="check"><input type="radio" name="sh_kind" id="sh_private" checked> ' + esc(t('Private: random key, others join with the QR code')) + '</label>' +
      '<label class="check"><input type="radio" name="sh_kind" id="sh_open"> ' + esc(t('Open: everybody who knows the name can read it')) + '</label>' +
      '<button type="submit" class="primary" id="sh_ok">' + esc(t('Create')) + '</button> <button type="button" onclick="SHARE.close()">' + esc(t('Cancel')) + '</button>' +
      '<div class="hint" id="sh_msg" role="status"></div></form>');
    $('sh_name').focus();
  },
  async add() {
    let name = $('sh_name').value.trim();
    const priv = $('sh_private').checked;
    // as on the display: open channels have # and small letters, otherwise others would get another key
    if (!priv) name = /^#*public$/i.test(name) ? 'Public' : '#' + name.replace(/^#+/, '').replace(/ /g, '-').toLowerCase();
    $('sh_ok').disabled = true; $('sh_msg').textContent = t('Please wait …');
    let d = {};
    try { d = (await postJSON('/api/node', {op: 'channel_add', name: name, private: priv})).data; } catch (e) { d.msg = 'No connection to the device'; }
    if (!d.ok) { $('sh_ok').disabled = false; $('sh_msg').textContent = trServer(d.msg || 'Error'); return; }
    if (SHARE.after) SHARE.after(d.id);
    if (d.id) SHARE.show(d.id); else SHARE.close();
  },

  async show(id) {
    const d = (await postJSON('/api/node', {op: 'channel_share', id: id})).data;
    if (!d.ok) { SHARE.open('<p>' + esc(trServer(d.msg || 'Error')) + '</p><button type="button" onclick="SHARE.close()">' + esc(t('Close')) + '</button>'); return; }
    const n = d.qr.length;
    let path = '';
    d.qr.forEach((r, y) => { for (const m of r.matchAll(/1+/g)) path += 'M' + (m.index + 4) + ' ' + (y + 4) + 'h' + m[0].length + 'v1h-' + m[0].length + 'z'; });
    SHARE.open('<div class="cardhead"><h2 data-noi18n style="overflow-wrap:anywhere">' + esc(d.name) + '</h2></div>' +
      '<svg id="sh_qr" viewBox="0 0 ' + (n + 8) + ' ' + (n + 8) + '" shape-rendering="crispEdges" role="img" aria-label="' + esc(t('QR code')) + '" style="display:block;width:100%;background:#fff"><path fill="#000" d="' + path + '"/></svg>' +
      '<p>' + esc(t('Scan this code with the MeshCore app to join the channel.')) + '</p>' +
      '<div class="hint">' + esc(t(d.name.startsWith('#') || d.name === 'Public' ? 'The channel is open: everybody who knows its name can read it.' : 'The code contains the key: everybody who has it can read and write.')) + '</div>' +
      '<div class="hint" id="sh_link" data-noi18n style="font-family:monospace;overflow-wrap:anywhere;user-select:all">' + esc(d.text) + '</div>' +
      '<button type="button" class="primary" onclick="SHARE.close()">' + esc(t('Close')) + '</button>');
  }
};
